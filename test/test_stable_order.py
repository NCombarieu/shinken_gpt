#!/usr/bin/env python

# What the administrator writes keeps its order, and two starts of the arbiter
# give the same result. The order of a set of strings depends on PYTHONHASHSEED.

import json
import os
import subprocess
import sys

from conf_from_text import ConfFromText, contacts, unittest
from shinken.util import strip_and_uniq

NAMES = ['z%d' % i for i in range(9, 0, -1)]
LIST = ','.join(NAMES)

OBJECTS = contacts(*NAMES) + ''.join("""
define resultmodulation{
    resultmodulation_name           %(name)s
    modulation_period               24x7
}
define businessimpactmodulation{
    business_impact_modulation_name %(name)s
    business_impact                 3
    modulation_period               24x7
}
define escalation{
    escalation_name                 %(name)s
    first_notification              1
    last_notification               2
    contacts                        z1
}
define notificationway{
    notificationway_name            %(name)s
    host_notification_period        24x7
    service_notification_period     24x7
    host_notification_commands      check
    service_notification_commands   check
}
define host{
    name                            %(name)s
    register                        0
}
define hostgroup{
    hostgroup_name                  %(name)s
}
define module{
    module_name                     %(name)s
    module_type                     %(name)s
}
define host{
    use                             gen-host
    host_name                       h-%(name)s
    hostgroups                      all
}
""" % {'name': name} for name in NAMES) + """
define contact{
    contact_name                    owner
    notificationways                %(list)s
}
define contactgroup{
    contactgroup_name               owners
    members                         %(list)s
}
define hostgroup{
    hostgroup_name                  all
}
define servicegroup{
    servicegroup_name               disks
}
define broker{
    broker_name                     b1
    modules                         %(list)s
}
define host{
    use                             %(list)s,gen-host
    host_name                       h1
    contacts                        %(list)s
    resultmodulations               %(list)s
    business_impact_modulations     %(list)s
    escalations                     %(list)s
    hostgroups                      %(list)s
}
define service{
    use                             gen-service
    hostgroup_name                  all
    service_description             s1
    servicegroups                   disks
}
""" % {'list': LIST}

# Runs in a process that has its own PYTHONHASHSEED
PRINT_ORDER = """
import json
import sys
import conftest  # the unittest of the test suite
from conf_from_text import ShinkenTest

test = ShinkenTest('__init__')
test.pickle_conf = False  # look at the configuration of the arbiter
test.setup_with_file(sys.argv[1])
assert test.conf.conf_is_correct
conf = test.conf
host = conf.hosts.find_by_name('h1')
found = {prop: [item.get_name() for item in getattr(host, prop)] for prop in (
    'contacts', 'resultmodulations', 'business_impact_modulations', 'escalations',
    'hostgroups', 'templates')}
found['tags'] = host.tags[:9]
found['notificationways'] = [nw.get_name() for nw in
                             conf.contacts.find_by_name('owner').notificationways]
found['modules'] = [mod.get_name() for mod in conf.brokers.find_by_name('b1').modules]
found['contactgroup'] = [c.get_name() for c in conf.contactgroups.find_by_name('owners').members]
found['hostgroup'] = [h.host_name[2:] for h in conf.hostgroups.find_by_name('all').members]
found['servicegroup'] = [s.host_name[2:] for s in
                         conf.servicegroups.find_by_name('disks').members]
found['services'] = [s.host_name[2:] for s in conf.services]
print('ORDER ' + json.dumps(found))
"""


class TestStableOrder(ConfFromText):

    def test_strip_and_uniq(self):
        self.assertEqual(['z', 'b', 'a'], strip_and_uniq([' z', 'b ', '', ' ', 'a', 'z', 'b']))

    def test_order_of_the_linked_objects(self):
        conf = self.write_conf(OBJECTS)
        for seed in ('1', '2'):
            res = subprocess.run([sys.executable, '-c', PRINT_ORDER, conf], check=True, text=True,
                                 cwd=os.path.dirname(os.path.abspath(__file__)),
                                 env=dict(os.environ, PYTHONHASHSEED=seed), stdout=subprocess.PIPE)
            line = [line for line in res.stdout.splitlines() if line.startswith('ORDER ')][0]
            for prop, found in json.loads(line[len('ORDER '):]).items():
                expected = NAMES + ['gen-host'] if prop == 'templates' else NAMES
                self.assertEqual(expected, found, '%s with the seed %s' % (prop, seed))


if __name__ == '__main__':
    unittest.main()
