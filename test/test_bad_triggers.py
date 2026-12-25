#!/usr/bin/env python

# The code of a trigger that cannot be read: the administrator knows which one it is.

import os

from conf_from_text import ConfFromText, unittest

HOST = """
define host{
    use                 gen-host
    host_name           h1
    trigger_name        %s
}
"""

# Written for Python 2. Not "except Exception, e:": it is valid again since Python 3.14, with
# another meaning
OLD_CODE = "# A comment\nif True:\n    print 'x'\n"


class TestBadTriggers(ConfFromText):

    def load_file(self, content, trigger_name='mine'):
        path = self.write_conf(HOST % trigger_name, params='triggers_dir=triggers\n')
        os.mkdir(os.path.join(self.conf_dir, 'triggers'))
        with open(os.path.join(self.conf_dir, 'triggers', 'mine.trig'), 'wb') as fd:
            fd.write(content)
        self.setup_with_file(path)

    def test_good_file(self):
        self.load_file(b"self.output = 'x'\n")
        self.assert_correct()
        trigger, = self.conf.hosts.find_by_name('h1').triggers
        self.assertEqual('mine', trigger.get_name())

    def test_python2_code(self):
        self.load_file(OLD_CODE.encode())
        self.assert_refused('trigger', '/triggers/mine.trig', 'line 3')

    def test_file_that_nobody_uses(self):
        self.load_file(OLD_CODE.encode(), trigger_name='')
        self.assert_refused('trigger', '/triggers/mine.trig', 'line 3')

    def test_null_character(self):
        self.load_file(b"self.output = '\0'\n")
        self.assert_refused('trigger', '/triggers/mine.trig')

    def test_other_encodings(self):
        # Like the .cfg files
        self.load_file("# déjà vu\nself.output = 'é'\n".encode('latin-1'))
        self.assert_correct()
        self.assertIn("/triggers/mine.trig' is not valid UTF-8", self.logs())
        trigger, = self.conf.hosts.find_by_name('h1').triggers
        self.assertIn("'é'", trigger.code_src)
        self.load_file(b"\xef\xbb\xbfself.output = 'x'\n")
        self.assert_correct()

    def test_the_directory_of_the_triggers_is_a_known_parameter(self):
        self.load_file(b"self.output = 'x'\n")
        self.assert_correct()
        self.assertNotIn('triggers_dir', self.logs())

    def test_inline_code(self):
        self.load("""define service{
    use                 gen-service
    host_name           h1,h2
    service_description s
    trigger             print 'x'
}
""" + ''.join("define host{\n use gen-host\n host_name %s\n}\n" % name for name in ('h1', 'h2')))
        self.assert_refused('trigger', "service 's'", 'test.cfg:1', 'line 1')
        self.assertEqual(1, self.logs().count('is not valid Python 3'))

    def test_error_while_running(self):
        """The traceback says which trigger has failed."""
        self.load_file(b"\nself.unknown_thing\n")
        self.assert_correct()
        host = self.sched.hosts.find_by_name('h1')
        host.eval_triggers()
        self.assertIn('File "<trigger mine>", line 2', self.logs())


if __name__ == '__main__':
    unittest.main()
