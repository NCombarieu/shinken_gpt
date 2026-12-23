#!/usr/bin/env python

# The configurations that the arbiter prepares for the schedulers.

from conf_from_text import ConfFromText, unittest
from shinken.safepickle import SafeUnpickler

REALM = """
define realm{
    realm_name          %(name)s
    default             %(default)s
}
define scheduler{
    scheduler_name      s-%(name)s
    address             192.0.2.1
    realm               %(name)s
}
define broker{
    broker_name         b-%(name)s
    address             192.0.2.1
    realm               %(name)s
}
define host{
    use                 gen-host
    host_name           h-%(name)s
    realm               %(name)s
}
"""


class TestSerializedConfs(ConfFromText):

    def check_realms(self, names, params=''):
        self.load(''.join(REALM % {'name': name, 'default': int(name == names[0])}
                          for name in names), params)
        self.assert_correct()
        self.conf.prepare_for_sending()
        self.assertTrue(self.conf.whole_conf_pack)
        for name in names:
            confs = self.conf.realms.find_by_name(name).serialized_confs
            self.assertEqual(1, len(confs))
            for data in confs.values():
                self.assertEqual(['h-' + name],
                                 [host.host_name for host in SafeUnpickler.loads(data).hosts])

    def test_one_realm(self):
        self.check_realms(['r1'])

    def test_two_realms(self):
        self.check_realms(['r1', 'r2'])

    def test_removed_option(self):
        """It stopped the arbiter with two realms, and always on Python 3.14."""
        self.check_realms(['r1', 'r2'], 'use_multiprocesses_serializer=1')
        self.conf.notice_about_useless_parameters()
        self.assertIn('The parameter use_multiprocesses_serializer is useless', self.logs())


if __name__ == '__main__':
    unittest.main()
