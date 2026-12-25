#!/usr/bin/env python

# The retention keeps the commands for the whole program, like DISABLE_NOTIFICATIONS.

import pickle
import time

from conf_from_text import ConfFromText, contacts, unittest

OBJECTS = contacts('ann') + """
define command{
    command_name    handler
    command_line    /bin/handler
}
define host{
    use                     gen-host
    host_name               h
    contacts                ann
    notification_options    d,r
}
define service{
    use                     gen-service
    host_name               h
    service_description     s
    contacts                ann
}
"""
# The command, its opposite, the option of shinken.cfg
SWITCHES = (
    ('DISABLE_NOTIFICATIONS', 'ENABLE_NOTIFICATIONS', 'enable_notifications'),
    ('STOP_EXECUTING_HOST_CHECKS', 'START_EXECUTING_HOST_CHECKS', 'execute_host_checks'),
    ('STOP_EXECUTING_SVC_CHECKS', 'START_EXECUTING_SVC_CHECKS', 'execute_service_checks'),
    ('STOP_ACCEPTING_PASSIVE_HOST_CHECKS', 'START_ACCEPTING_PASSIVE_HOST_CHECKS',
     'accept_passive_host_checks'),
    ('STOP_ACCEPTING_PASSIVE_SVC_CHECKS', 'START_ACCEPTING_PASSIVE_SVC_CHECKS',
     'accept_passive_service_checks'),
    ('DISABLE_EVENT_HANDLERS', 'ENABLE_EVENT_HANDLERS', 'enable_event_handlers'),
    ('DISABLE_FLAP_DETECTION', 'ENABLE_FLAP_DETECTION', 'enable_flap_detection'),
    ('DISABLE_PERFORMANCE_DATA', 'ENABLE_PERFORMANCE_DATA', 'process_performance_data'),
    ('START_OBSESSING_OVER_HOST_CHECKS', 'STOP_OBSESSING_OVER_HOST_CHECKS', 'obsess_over_hosts'),
    ('START_OBSESSING_OVER_SVC_CHECKS', 'STOP_OBSESSING_OVER_SVC_CHECKS', 'obsess_over_services'),
    ('DISABLE_HOST_FRESHNESS_CHECKS', 'ENABLE_HOST_FRESHNESS_CHECKS', 'check_host_freshness'),
    ('DISABLE_SERVICE_FRESHNESS_CHECKS', 'ENABLE_SERVICE_FRESHNESS_CHECKS',
     'check_service_freshness'),
)
MESSAGE = 'The retention keeps what the external commands changed for all the hosts and services'


class TestRetentionProgram(ConfFromText):

    def start(self, params='', objects=OBJECTS):
        self.load(objects, params='enable_flap_detection=1\n' + params)
        self.assert_correct()

    def restart(self, params='', change=None, objects=OBJECTS):
        data = pickle.loads(pickle.dumps(self.sched.get_retention_data(), 2))
        if change:
            change(data)
        self.start(params, objects)
        self.sched.restore_retention_data(data)

    def command(self, *lines):
        for line in lines:
            self.sched.run_external_command('[%d] %s' % (time.time(), line))

    def state(self):
        return [getattr(self.sched.conf, option) for _, _, option in SWITCHES]

    def test_switches(self):
        self.start()
        configured = self.state()
        self.command(*[line for line, _, _ in SWITCHES])
        changed = self.state()
        self.assertEqual([not value for value in configured], changed)
        for _ in range(2):  # it is saved again
            self.restart()
            self.assertEqual(changed, self.state())
            self.assertIn(MESSAGE, self.logs())
            for _, _, option in SWITCHES:
                self.assertIn('%s=' % option, self.logs())
            # The hosts and the services know it, and the brokers too
            host = self.sched.hosts.find_by_name('h')
            self.assertEqual((False, False), (host.enable_notifications, host.execute_checks))
            self.assertIn('update_program_status', [b.type for b in self.sched.broks])
        self.command(*[line for _, line, _ in SWITCHES])
        self.restart()
        self.assertEqual(configured, self.state())
        self.assertNotIn(MESSAGE, self.logs())

    def test_no_notification_after_a_restart(self):
        self.start()
        self.command('DISABLE_NOTIFICATIONS')
        self.restart()
        host = self.sched.hosts.find_by_name('h')
        self.scheduler_loop(2, [[host, 2, 'DOWN']])
        self.assertEqual('HARD', host.state_type)
        self.assertNotIn('HOST NOTIFICATION', self.logs())

    def test_event_handlers(self):
        self.start()
        self.command('CHANGE_GLOBAL_HOST_EVENT_HANDLER;handler',
                     'CHANGE_GLOBAL_SVC_EVENT_HANDLER;handler')
        self.restart()
        for item in (self.sched.hosts.find_by_name('h'),
                     self.sched.services.find_srv_by_name_and_hostname('h', 's')):
            self.assertEqual('/bin/handler', item.global_event_handler.command.command_line)
        self.assertIn('global_host_event_handler=handler', self.logs())
        # The command is gone
        self.restart(objects=OBJECTS.replace('handler', 'renamed'))
        self.assertFalse(self.sched.conf.global_host_event_handler)
        self.assertIn("The global_host_event_handler 'handler' that an external command gave does "
                      "not exist any more", self.logs())

    def test_configuration_wins_if_not_modified(self):
        self.start()
        self.command('DISABLE_FLAP_DETECTION')
        self.restart('enable_notifications=0\nobsess_over_hosts=1\n')
        self.assertEqual((False, True, False), (
            self.sched.conf.enable_notifications, self.sched.conf.obsess_over_hosts,
            self.sched.conf.enable_flap_detection))

    def test_not_kept(self):
        self.start()
        self.command('DISABLE_NOTIFICATIONS')
        self.restart('use_retained_program_state=0\n')
        self.assertTrue(self.sched.conf.enable_notifications)
        self.assertNotIn(MESSAGE, self.logs())

    def test_other_versions(self):
        self.start()
        self.command('DISABLE_NOTIFICATIONS')
        # An older one does not write this part, a newer one can have more options
        self.restart(change=lambda data: data.pop('program'))
        self.assertTrue(self.sched.conf.enable_notifications)
        self.restart(change=lambda data: data['program'].update(new_option=1))
        self.assertNotIn(MESSAGE, self.logs())
        self.assertFalse(hasattr(self.sched.conf, 'new_option'))


if __name__ == '__main__':
    unittest.main()
