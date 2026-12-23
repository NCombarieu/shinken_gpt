#!/usr/bin/env python

# The retention keeps what the external commands changed in the hosts and the services.

import pickle
import time

from conf_from_text import ConfFromText, unittest

OBJECTS = """
define poller{
    poller_name         p
    address             localhost
    poller_tags         None,lan
}
define reactionner{
    reactionner_name    r
    address             localhost
    reactionner_tags    None,dmz
}
define timeperiod{
    timeperiod_name work
    alias           never now
}
define command{
    command_name    other
    command_line    /bin/other
}
define command{
    command_name    handler
    command_line    /bin/handler
}
define host{
    use                 gen-host
    host_name           h
    check_interval      5
    retry_interval      1
    event_handler       check
    poller_tag          lan
    reactionner_tag     dmz
    _LEVEL              1
    _ROOM               a
}
define service{
    use                 gen-service
    host_name           h
    service_description s
    event_handler       check
    poller_tag          lan
    reactionner_tag     dmz
    _LEVEL              1
    _ROOM               a
}
"""

COMMANDS = (
    'CHANGE_NORMAL_%(kind)s_CHECK_INTERVAL;%(name)s;7',
    'CHANGE_RETRY_%(kind)s_CHECK_INTERVAL;%(name)s;4',
    'CHANGE_MAX_%(kind)s_CHECK_ATTEMPTS;%(name)s;9',
    'CHANGE_%(kind)s_CHECK_TIMEPERIOD;%(name)s;work',
    'CHANGE_%(kind)s_NOTIFICATION_TIMEPERIOD;%(name)s;work',
    'CHANGE_%(kind)s_CHECK_COMMAND;%(name)s;other',
    'CHANGE_%(kind)s_EVENT_HANDLER;%(name)s;handler',
    'CHANGE_CUSTOM_%(kind)s_VAR;%(name)s;_LEVEL;2',
)
CONFIGURATION = (5, 1, 2, '24x7', '24x7', 'check', 'check', {'_LEVEL': '1', '_ROOM': 'a'})
CHANGED = (7, 4, 9, 'work', 'work', 'other', 'handler', {'_LEVEL': '2', '_ROOM': 'a'})
# What the versions before this one save
OLD_PROPERTIES = ('check_interval', 'retry_interval', 'max_check_attempts', 'check_period',
                  'notification_period', 'check_command', 'event_handler', 'check_freshness',
                  'modified_customs')


class TestRetentionChanges(ConfFromText):

    def start(self, objects=OBJECTS, data=None):
        self.load(objects)
        self.assert_correct()
        self.host = self.sched.hosts.find_by_name('h')
        self.service = self.sched.services.find_srv_by_name_and_hostname('h', 's')
        self.items = ((self.host, 'HOST', 'h'), (self.service, 'SVC', 'h;s'))
        if data:
            self.sched.restore_retention_data(data)

    def restart(self, objects=OBJECTS, change=None):
        """Load the configuration again, with the retention of the current scheduler."""
        data = pickle.loads(pickle.dumps(self.sched.get_retention_data(), 2))
        for item in (data['hosts']['h'], data['services']['h', 's']):
            if change:
                change(item)
        self.start(objects, data)

    def command(self, line):
        self.sched.run_external_command('[%d] %s' % (time.time(), line))

    def change_all(self):
        for _, kind, name in self.items:
            for line in COMMANDS:
                if kind == 'HOST' and '_NOTIFICATION_TIMEPERIOD' in line:
                    continue
                self.command(line % {'kind': kind, 'name': name})
        # There is no command for this one: like the command for a service
        if self.host.notification_period.get_name() != 'work':
            self.host.set_modified('notification_period')
            self.host.notification_period = self.sched.timeperiods.find_by_name('work')

    def values(self, item):
        return (item.check_interval, item.retry_interval, item.max_check_attempts,
                item.check_period.get_name(), item.notification_period.get_name(),
                item.check_command.call, item.event_handler.call, item.customs)

    def test_changes_are_kept(self):
        self.start()
        self.change_all()
        for _ in range(2):  # and a second restart changes nothing
            self.restart()
            for item, _, _ in self.items:
                self.assertEqual(CHANGED, self.values(item))
                self.assertEqual(1024 + 2048 + 4096 + 16384 + 65536 + 512 + 256 + 32768,
                                 item.modified_attributes)
                # The new command is a real one, for the pollers and reactionners of the item
                self.assertEqual('/bin/other', item.check_command.command.command_line)
                self.assertEqual('lan', item.check_command.poller_tag)
                self.assertEqual('dmz', item.event_handler.reactionner_tag)
            self.assertNotIn('does not exist any more', self.logs())

    def test_event_handler_and_its_reactionner(self):
        self.start()
        self.change_all()
        for item, _, _ in self.items:
            self.assertEqual('dmz', item.event_handler.reactionner_tag)
            item.get_event_handlers(True)
            self.assertEqual(['dmz'], [a.reactionner_tag for a in item.actions
                                       if a.is_a == 'eventhandler'])

    def test_checks_after_the_restart(self):
        self.start()
        self.command('CHANGE_HOST_CHECK_COMMAND;h;other')
        self.restart()
        self.host.checks_in_progress = []
        self.host.launch_check(time.time(), force=True)
        self.assertEqual('/bin/other', self.host.checks_in_progress[0].command)

    def test_configuration_wins_if_not_modified(self):
        self.start()
        self.command('CHANGE_CUSTOM_HOST_VAR;h;_LEVEL;2')
        self.command('CHANGE_CUSTOM_SVC_VAR;h;s;_LEVEL;2')
        objects = OBJECTS.replace('_ROOM               a', '_ROOM  b\n    max_check_attempts  4')
        objects = objects.replace('event_handler       check', 'check_period  work')
        self.restart(objects)
        for item, _, _ in self.items:
            self.assertEqual((4, 'work', {'_LEVEL': '2', '_ROOM': 'b'}), (
                item.max_check_attempts, item.check_period.get_name(), item.customs))
            self.assertFalse(item.event_handler)

    def test_period_and_command_that_are_gone(self):
        self.start()
        self.change_all()
        objects = OBJECTS.replace('timeperiod_name work', 'timeperiod_name renamed')
        objects = objects.replace('command_name    other', 'command_name    renamed')
        objects = objects.replace('command_name    handler', 'command_name    removed')
        self.restart(objects)
        for item, _, _ in self.items:
            self.assertEqual(CHANGED[:3] + CONFIGURATION[3:7] + CHANGED[7:], self.values(item))
            self.assertEqual(1024 + 2048 + 4096 + 32768, item.modified_attributes)
        for prop, name in (('check_period', 'work'), ('notification_period', 'work'),
                           ('check_command', 'other'), ('event_handler', 'handler')):
            self.assertIn("The %s '%s' that an external command gave to the service 'h/s'" %
                          (prop, name), self.logs())

    def test_file_of_an_older_version(self):
        """It has the bits, not the values: the bits must not say that there are changes."""
        self.start()
        self.change_all()
        self.command('DISABLE_HOST_CHECK;h')
        self.command('DISABLE_SVC_CHECK;h;s')

        def old(data):
            for prop in OLD_PROPERTIES:
                data.pop(prop, None)
        self.restart(change=old)
        for item, _, _ in self.items:
            self.assertEqual(CONFIGURATION, self.values(item))
            self.assertEqual((2, False), (item.modified_attributes, item.active_checks_enabled))
        self.assertIn("What the external commands changed in the host 'h' is not in the",
                      self.logs())
        # Only once
        self.restart()
        self.assertNotIn('What the external commands changed', self.logs())

    def test_file_for_an_older_version(self):
        """It only looks at the properties that it knows, with the types that it knows."""
        self.start()
        self.change_all()
        data = self.sched.get_retention_data()
        for item in (data['hosts']['h'], data['services']['h', 's']):
            self.assertEqual({'check_interval': 7, 'retry_interval': 4, 'max_check_attempts': 9,
                              'check_period': 'work', 'notification_period': 'work',
                              'check_command': 'other', 'event_handler': 'handler',
                              'modified_customs': {'_LEVEL': '2'}},
                             {prop: item[prop] for prop in OLD_PROPERTIES if prop in item})

    def test_no_change_no_data(self):
        self.start()
        data = self.sched.get_retention_data()
        for item in (data['hosts']['h'], data['services']['h', 's']):
            self.assertEqual([], [prop for prop in OLD_PROPERTIES if prop in item])

    def test_custom_variables_do_not_mix(self):
        self.start()
        self.command('CHANGE_CUSTOM_HOST_VAR;h;_LEVEL;2')
        self.assertEqual('1', self.service.customs['_LEVEL'])
        self.assertEqual({}, self.service.modified_customs)

    def test_freshness_check(self):
        """CHANGE_SVC_MODATTR can enable it."""
        self.start()
        self.assertFalse(self.service.check_freshness)
        self.command('CHANGE_SVC_MODATTR;h;s;8192')
        self.assertTrue(self.service.check_freshness)
        self.restart()
        self.assertTrue(self.service.check_freshness)


if __name__ == '__main__':
    unittest.main()
