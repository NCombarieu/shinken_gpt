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


if __name__ == '__main__':
    unittest.main()
