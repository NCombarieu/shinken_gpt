#!/usr/bin/env python

# How the hosts are shared between the schedulers of a realm.

from conf_from_text import ConfFromText, unittest


class TestSpreadHosts(ConfFromText):

    def spread(self, packs, schedulers=('weight 1',) * 3, services=0):
        """Load packs of linked hosts and get the names of the hosts of each scheduler.

        :param packs: number of hosts of each pack
        :param schedulers: the properties of each one
        :param services: number of services of the first host of each pack
        """
        objects = "define realm{\n realm_name All\n default 1\n}\n"
        for i, props in enumerate(schedulers):
            objects += ("define scheduler{\n scheduler_name s%d\n address 192.0.2.%d\n"
                        " realm All\n %s\n}\n" % (i, i + 1, props))
        for i, size in enumerate(packs):
            for j in range(size):
                parent = ' parents h%d-0\n' % i if j else ''
                objects += "define host{\n use gen-host\n host_name h%d-%d\n%s}\n" % (i, j, parent)
        for i in range(services):
            objects += ("define service{\n use gen-service\n host_name h0-0\n"
                        " service_description s%d\n}\n" % i)
        self.load(objects)
        realm = self.conf.realms.find_by_name('All')
        confs = [conf for (_, conf) in sorted(self.conf.confs.items())]
        hosts = {sched.get_name(): sorted(host.host_name for host in conf.hosts)
                 for sched, conf in zip(realm.get_nominal_schedulers(), confs)}
        return [hosts[name] for name in sorted(hosts)]

    def sizes(self, *args, **kwargs):
        res = [len(hosts) for hosts in self.spread(*args, **kwargs)]
        self.assert_correct()
        return res

    def test_single_hosts(self):
        self.assertEqual([100, 100, 100], self.sizes([1] * 300))

    def test_packs_of_different_sizes(self):
        """The three big packs came to the same scheduler."""
        hosts = self.spread([20, 1, 1] * 10)
        self.assert_correct()
        sizes = [len(names) for names in hosts]
        self.assertEqual(220, sum(sizes))
        self.assertLess(max(sizes) - min(sizes), 20)
        # The linked hosts are together
        for i in range(0, 30, 3):
            pack = {'h%d-%d' % (i, j) for j in range(20)}
            self.assertEqual([0, 0, 20], sorted(len(pack.intersection(names)) for names in hosts))

    def test_same_result_at_each_load(self):
        packs = [20, 1, 1, 3, 7] * 5
        self.assertEqual(self.spread(packs), self.spread(packs))

    def test_weights(self):
        self.assertEqual([100, 100, 200],
                         self.sizes([1] * 400, ('weight 1', 'weight 1', 'weight 2')))
        self.assertEqual([6, 0, 6], self.sizes([1] * 12, ('weight 1', 'weight 0', 'weight 1')))

    def test_spare_scheduler(self):
        """A spare scheduler has no hosts of its own."""
        self.assertEqual([10, 10], self.sizes([1] * 20, ('weight 1', 'spare 1', 'weight 1')))

    def test_services_count(self):
        """A host with 9 services is as much work as 10 hosts."""
        self.assertEqual([1, 10],
                         sorted(self.sizes([1] * 11, ('weight 1', 'weight 1'), services=9)))

    def test_no_weight_at_all(self):
        self.spread([1], ('weight 0',))
        self.assertFalse(self.conf.conf_is_correct)
        self.assertIn('The realm All has hosts but all the schedulers have a weight of 0!',
                      ''.join(self.conf.configuration_errors))


if __name__ == '__main__':
    unittest.main()
