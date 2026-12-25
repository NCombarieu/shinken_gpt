#!/usr/bin/env python

"""stalking_options: each new text of a check is written in the log of the scheduler."""

from conf_from_text import ConfFromText, unittest

OBJECTS = """
define host{
    use                     gen-host
    host_name               h1
    stalking_options        %s
}
define service{
    use                     gen-service
    host_name               h1
    service_description     raid
    stalking_options        %s
}
"""


class TestStalking(ConfFromText):

    def stalked(self, item, *results):
        """The lines written for each of the results."""
        lines = []
        for status, output in results:
            self.clear_logs()
            self.scheduler_loop(1, [[item, status, output]], verbose=False)
            lines.append([line.split('Stalking ')[1] for line in self.logs().splitlines()
                          if 'Stalking' in line])
        return lines

    def test_only_the_new_texts(self):
        self.load(OBJECTS % ('o,d,u', 'o,w,c,u'))
        self.assert_correct()
        host = self.sched.hosts.find_by_name('h1')
        service = self.sched.services.find_srv_by_name_and_hostname('h1', 'raid')
        for item, name in ((host, 'h1'), (service, 'h1/raid')):
            with self.subTest(item=name):
                self.assertEqual(
                    [[name + ': fine'], [], [name + ': disk 3 slow'], [], [name + ': lost']],
                    self.stalked(item, (0, 'fine'), (0, 'fine'), (0, 'disk 3 slow'),
                                 (0, 'disk 3 slow'), (2, 'lost')))

    def test_only_the_chosen_states(self):
        self.load(OBJECTS % ('d', 'c'))
        host = self.sched.hosts.find_by_name('h1')
        service = self.sched.services.find_srv_by_name_and_hostname('h1', 'raid')
        for item, name in ((host, 'h1'), (service, 'h1/raid')):
            with self.subTest(item=name):
                self.assertEqual([[], [], [name + ': lost']],
                                 self.stalked(item, (0, 'fine'), (0, 'slow'), (2, 'lost')))

    def test_the_states_of_a_host(self):
        """The codes 2 and 3 of a plugin put a host DOWN, and 1 with the aggressive checks only"""
        results = (0, 'a'), (1, 'b'), (2, 'c'), (3, 'd')
        for options, aggressive, expected in (('o', 0, 'ab'), ('d', 0, 'cd'), ('u', 0, 'd'),
                                              ('o', 1, 'a'), ('d', 1, 'bcd'), ('o,d', 0, 'abcd')):
            with self.subTest(options=options, aggressive=aggressive):
                self.load(OBJECTS % (options, 'n'), 'use_aggressive_host_checking=%d\n' % aggressive)
                host = self.sched.hosts.find_by_name('h1')
                lines = self.stalked(host, *results)
                self.assertEqual([['h1: ' + text] if text in expected else []
                                  for _, text in results], lines)

    def test_the_state_is_the_one_after_the_modulations(self):
        for before, after, options, expected in (
                (2, 0, 'o', True), (2, 0, 'd', False), (0, 2, 'd', True), (0, 2, 'o', False),
                (1, 2, 'd', True), (3, 0, 'o', True), (3, 0, 'd,u', False)):
            with self.subTest(before=before, after=after, options=options):
                modulation = (OBJECTS % (options, options.replace('d', 'c'))).replace(
                    '    stalking', '    resultmodulations       rm\n    stalking')
                self.load(modulation + '''
define resultmodulation{
    resultmodulation_name   rm
    exit_codes_match        %d
    exit_code_modulation    %d
}
''' % (before, after))
                self.assert_correct()
                host = self.sched.hosts.find_by_name('h1')
                service = self.sched.services.find_srv_by_name_and_hostname('h1', 'raid')
                for item, name in ((host, 'h1'), (service, 'h1/raid')):
                    self.assertEqual([[name + ': text']] if expected else [[]],
                                     self.stalked(item, (before, 'text')))


if __name__ == '__main__':
    unittest.main()
