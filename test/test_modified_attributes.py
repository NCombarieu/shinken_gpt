#!/usr/bin/env python

# CHANGE_HOST_MODATTR and CHANGE_SVC_MODATTR: 0 gives the configuration back.

import time

import test_retention_changes as changes
from conf_from_text import ConfFromText, unittest
from test_retention_changes import CHANGED, CONFIGURATION, OBJECTS

SWITCHES = (
    # bit, property, command to disable it, command to enable it
    (1, 'notifications_enabled', 'DISABLE_%s_NOTIFICATIONS', 'ENABLE_%s_NOTIFICATIONS'),
    (2, 'active_checks_enabled', 'DISABLE_%s_CHECK', 'ENABLE_%s_CHECK'),
    (4, 'passive_checks_enabled', 'DISABLE_PASSIVE_%s_CHECKS', 'ENABLE_PASSIVE_%s_CHECKS'),
    (8, 'event_handler_enabled', 'DISABLE_%s_EVENT_HANDLER', 'ENABLE_%s_EVENT_HANDLER'),
    (16, 'flap_detection_enabled', 'DISABLE_%s_FLAP_DETECTION', 'ENABLE_%s_FLAP_DETECTION'),
    (64, 'process_perf_data', None, None),
    (128, 'obsess_over_%s', 'STOP_OBSESSING_OVER_%s', 'START_OBSESSING_OVER_%s'),
    (8192, 'check_freshness', None, None),
)


class TestModifiedAttributes(ConfFromText):

    start = changes.TestRetentionChanges.start
    restart = changes.TestRetentionChanges.restart
    command = changes.TestRetentionChanges.command
    change_all = changes.TestRetentionChanges.change_all
    values = changes.TestRetentionChanges.values

    def modattr(self, kind, name, value):
        self.clear_logs()
        del self.sched.broks[:]
        self.command('CHANGE_%s_MODATTR;%s;%d' % (kind, name, value))

    def switches(self):
        for item, kind, name in self.items:
            for bit, prop, disable, enable in SWITCHES:
                if '%s' in prop:
                    prop = prop % item.my_type
                with self.subTest(item=name, prop=prop):
                    yield item, kind, name, bit, prop, disable, enable

    def test_switches(self):
        self.start()
        for item, kind, name, bit, prop, _, _ in self.switches():
            configured = getattr(item, prop)
            for value, expected in ((bit, not configured), (bit, not configured), (0, configured)):
                self.modattr(kind, name, value)
                self.assertEqual((value, expected), (item.modified_attributes, getattr(item, prop)))
                # Livestatus knows it
                self.assertIn('update_%s_status' % item.my_type, [b.type for b in self.sched.broks])

    def test_reset_after_commands(self):
        """Disabled then enabled again: the value is the one of the configuration already."""
        self.start()
        for item, kind, name, bit, prop, disable, enable in self.switches():
            if not disable:
                continue
            configured = getattr(item, prop)
            for commands in ((disable,), (enable,), (disable, enable), (enable, disable)):
                for command in commands:
                    self.command('%s;%s' % (command % kind, name))
                self.modattr(kind, name, 0)
                self.assertEqual((0, configured), (item.modified_attributes, getattr(item, prop)))

    def test_reset_of_the_values(self):
        self.start()
        self.change_all()
        for item, kind, name in self.items:
            self.assertEqual(CHANGED, self.values(item))
            self.modattr(kind, name, item.modified_attributes & 1024)
            self.assertEqual(CHANGED[:1] + CONFIGURATION[1:], self.values(item))
            self.modattr(kind, name, 0)
            self.assertEqual(CONFIGURATION, self.values(item))
            self.assertEqual({}, item.modified_customs)
        data = self.sched.get_retention_data()
        self.assertNotIn('check_command', data['hosts']['h'])

    def test_reset_after_a_restart(self):
        """The configuration can be another one since the commands."""
        self.start()
        self.change_all()
        self.command('DISABLE_HOST_CHECK;h')
        self.command('DISABLE_SVC_CHECK;h;s')
        self.restart(OBJECTS.replace('_ROOM               a',
                                     '_ROOM  b\n    max_check_attempts  4'))
        for item, kind, name in self.items:
            self.assertFalse(item.active_checks_enabled)
            self.modattr(kind, name, 0)
            self.assertTrue(item.active_checks_enabled)
            self.assertEqual((5, 1, 4) + CONFIGURATION[3:7] + ({'_LEVEL': '1', '_ROOM': 'b'},),
                             self.values(item))
        self.restart()
        for item, kind, name in self.items:
            self.assertEqual((0, True), (item.modified_attributes, item.active_checks_enabled))
            self.assertEqual(CONFIGURATION, self.values(item))

    def test_other_bits(self):
        """Nothing is known about them: only the value changes."""
        self.start()
        for item, kind, name in self.items:
            values = self.values(item)
            self.modattr(kind, name, 2 ** 20 + 512)
            self.assertEqual((2 ** 20 + 512, values), (item.modified_attributes, self.values(item)))


if __name__ == '__main__':
    unittest.main()
