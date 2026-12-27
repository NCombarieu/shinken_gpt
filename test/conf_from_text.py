"""Base class for the tests that load a configuration written in the test."""

import os
import shutil
import tempfile

from shinken_test import ShinkenTest, unittest  # noqa: F401 (unittest is for the tests)

# Enough for a correct configuration: the tests only add what they check
BASE = """
define command{
    command_name    check
    command_line    /bin/true
}
define timeperiod{
    timeperiod_name 24x7
    alias           always
    monday          00:00-24:00
    tuesday         00:00-24:00
    wednesday       00:00-24:00
    thursday        00:00-24:00
    friday          00:00-24:00
    saturday        00:00-24:00
    sunday          00:00-24:00
}
define notificationway{
    notificationway_name            nw
    service_notification_period     24x7
    host_notification_period        24x7
    service_notification_options    w,u,c,r
    host_notification_options       d,u,r
    service_notification_commands   check
    host_notification_commands      check
}
define host{
    name                    gen-host
    register                0
    check_command           check
    max_check_attempts      2
    check_period            24x7
    notification_period     24x7
    notification_interval   60
}
define service{
    name                    gen-service
    register                0
    check_command           check
    max_check_attempts      2
    check_interval          5
    retry_interval          1
    check_period            24x7
    notification_period     24x7
    notification_interval   60
}
"""


def contacts(*names):
    """Definitions of contacts that only have a name."""
    return ''.join("define contact{\n contact_name %s\n notificationways nw\n}\n" % name
                   for name in names)


class ConfFromText(ShinkenTest):

    def setUp(self):
        pass  # each test loads its own configuration

    def write_conf(self, objects, params='', base=BASE):
        """Write a configuration and return the path of its main file.

        The objects start on the first line of ``test.cfg``, so a test knows
        the line numbers of what it defines.
        """
        self.conf_dir = tempfile.mkdtemp(prefix='shinken-conf-')
        self.addCleanup(shutil.rmtree, self.conf_dir, ignore_errors=True)
        for name, content in (('base.cfg', base), ('test.cfg', objects),
                              ('shinken.cfg', "cfg_file=base.cfg\ncfg_file=test.cfg\n"
                                              "modules_dir=/nonexistent\n" + params)):
            with open(os.path.join(self.conf_dir, name), 'w', encoding='utf-8') as fd:
                fd.write(content)
        return os.path.join(self.conf_dir, 'shinken.cfg')

    def load(self, objects, params='', base=BASE):
        self.setup_with_file(self.write_conf(objects, params, base))
        return self.conf

    def logs(self):
        """What was logged by the arbiter, then by the scheduler, as one text."""
        res = []
        broks = list(self.broks)
        if hasattr(self, 'sched'):
            broks.extend(self.sched.broks)
        for brok in broks:
            if brok.type == 'log':
                brok.prepare()
                res.append(brok.data['log'])
        return ''.join(res)

    def assert_correct(self):
        self.assertTrue(self.conf.conf_is_correct, self.logs())

    def assert_refused(self, *messages):
        """The configuration is refused, and one same log line has all the messages."""
        self.assertFalse(self.conf.conf_is_correct)
        for line in self.logs().splitlines():
            if all(message in line for message in messages):
                return
        self.fail("no line with %r in:\n%s" % (messages, self.logs()))

    def names(self, items):
        return sorted(item.get_name() for item in items)
