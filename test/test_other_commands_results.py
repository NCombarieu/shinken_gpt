#!/usr/bin/env python

# The results of the commands that a scheduler launches beside the checks and the
# notifications: event handler, snapshot, performance data, obsession.

import time

from conf_from_text import ConfFromText, unittest

KINDS = {'handler': 'event handler', 'snapshot': 'snapshot', 'perfdata': 'perfdata_command'}
OBSESS = {'host': 'ochp_command', 'service': 'ocsp_command'}
NAMES = ('handler', 'snapshot', 'perfdata', 'obsess')
OBJECTS = ''.join("""
define command{
    command_name    %s
    command_line    /bin/%s $HOSTNAME$
    reactionner_tag %s
}
""" % (name, name, tag) for name, tag in zip(NAMES, ('None', 'None', 'tag', 'tag'))) + """
define reactionner{
    reactionner_name    reactionner
    address             localhost
    reactionner_tags    None,tag
}
define host{
    use                     gen-host
    host_name               h
    event_handler           handler
    event_handler_enabled   1
    snapshot_enabled        1
    snapshot_command        snapshot
    snapshot_criteria       d
    max_check_attempts      1
    process_perf_data       1
    obsess_over_host        1
}
define service{
    use                     gen-service
    host_name               h
    service_description     s
    event_handler           handler
    event_handler_enabled   1
    snapshot_enabled        1
    snapshot_command        snapshot
    snapshot_criteria       c
    max_check_attempts      1
    process_perf_data       1
    obsess_over_service     1
}
"""
PARAMS = """
obsess_over_hosts=1
obsess_over_services=1
ochp_command=obsess
ocsp_command=obsess
host_perfdata_command=perfdata
service_perfdata_command=perfdata
"""


class TestOtherCommandsResults(ConfFromText):

    def setUp(self):
        self.load(OBJECTS, params=PARAMS)
        self.assert_correct()
        self.items = (self.sched.hosts.find_by_name('h'),
                      self.sched.services.find_srv_by_name_and_hostname('h', 's'))

    def launch(self, item):
        """Give a bad result to the item: return the commands that it launches, by name"""
        item.last_snapshot = 0
        for code in (0, 2):
            self.sched.actions.clear()
            item.checks_in_progress = []
            self.fake_check(item, code, 'BAD | a=1')
            self.sched.consume_results()
            self.sched.get_new_actions()
        actions = [a for a in self.sched.actions.values() if a.is_a == 'eventhandler']
        launched = {}
        for name in NAMES:
            launched[name], = [a for a in actions if '/bin/%s ' % name in a.command]
        return launched

    def result(self, action, **values):
        """What a reactionner gives back"""
        result = action.copy_shell()
        for name, value in dict({'status': 'done', 'exit_status': 0, 'output': 'fine',
                                 'execution_time': 15.0}, **values).items():
            setattr(result, name, value)
        self.sched.waiting_results.append(result)
        self.sched.consume_results()
        self.assertEqual('zombie', action.status)

    def test_timeout(self):
        for item in self.items:
            for name, action in self.launch(item).items():
                self.clear_logs()
                self.result(action, status='timeout', exit_status=3)
                self.assertIn("%s %s of '%s' timed out after 15 seconds" % (
                    item.my_type.capitalize(), KINDS.get(name, OBSESS[item.my_type]),
                    item.get_full_name()), self.logs())

    def test_exit_code(self):
        for item in self.items:
            for name, action in self.launch(item).items():
                self.clear_logs()
                self.result(action, exit_status=2, output='no such unit')
                self.assertIn("%s %s of '%s' raised an error (exit code=2): 'no such unit'" % (
                    item.my_type.capitalize(), KINDS.get(name, OBSESS[item.my_type]),
                    item.get_full_name()), self.logs())
                # It can hold passwords
                self.assertNotIn(action.command, self.logs())
            # The commands that run after each check do not fill the log
            for name, action in self.launch(item).items():
                self.clear_logs()
                self.result(action, exit_status=2)
                self.assertEqual(name in ('handler', 'snapshot'), 'raised an error' in self.logs())
            for action in self.launch(item).values():
                self.clear_logs()
                self.result(action)
                self.assertNotRegex(self.logs(), 'raised an error|timed out')

    def test_lost(self):
        """The reactionner took the commands and died"""
        for item in self.items:
            launched = self.launch(item)
            for action in launched.values():
                action.status, action.polled_at, action.worker = 'inpoller', time.time(), 'gone'
            time.sleep(item.get_time_to_orphanage() + 1)
            self.sched.check_orphaned()
            self.assertEqual(['scheduled'] * 4, [action.status for action in launched.values()])

    def test_reactionner_tag(self):
        for item in self.items:
            self.assertEqual(
                {'handler': 'None', 'snapshot': 'None', 'perfdata': 'tag', 'obsess': 'tag'},
                {name: action.reactionner_tag for name, action in self.launch(item).items()})


if __name__ == '__main__':
    unittest.main()
