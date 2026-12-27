#!/usr/bin/env python

# "shinken-arbiter -v" names the options that change nothing.

import logging
import os

from conf_from_text import ConfFromText, unittest

from shinken.daemon import Daemon


class TestUnmanagedOptions(ConfFromText):

    def warnings(self, objects, params=''):
        self.load(objects, params)
        self.assert_correct()
        with self.assertLogs('Shinken', logging.WARNING) as logs:
            logging.getLogger('Shinken').warning('start')
            self.conf.warn_about_unmanaged_parameters()
            self.conf.warn_about_unmanaged_directives()
        return logs.output[1:]

    def test_shinken_cfg(self):
        params = {'log_host_retries': 1, 'log_service_retries': 1, 'log_rotation_method': 'd',
                  'service_freshness_check_interval': 60, 'host_freshness_check_interval': 60,
                  'broker_module': 'x', 'pack_distribution_file': 'x', 'webui_lock_file': 'x',
                  'webui_port': 8080, 'webui_host': '0.0.0.0', 'graceful_enabled': 1,
                  'hard_ssl_name_check': 1, 'http_backend': 'auto'}
        logs = ' '.join(self.warnings('', ''.join('%s=%s\n' % item for item in params.items())))
        for name in params:
            with self.subTest(name=name):
                self.assertIn(name, logs)
        self.assertEqual([], self.warnings(''))

    def test_directives_of_the_objects(self):
        host = 'define host{\n use gen-host\n host_name %s\n %s\n}\n'
        service = ('define service{\n use gen-service\n host_name h1\n service_description s1\n'
                   ' %s\n}\n')
        # What Shinken always does: a configuration of Nagios has them everywhere
        self.assertEqual([], self.warnings(
            host % ('h1', 'retain_status_information 1\n retain_nonstatus_information 1') +
            service % 'parallelize_check 1\n merge_host_contacts 0'))

        first, second = self.warnings(
            host % ('h1', 'retain_status_information 0') +
            host % ('h2', 'retain_status_information 0') + service % 'merge_host_contacts 1')
        self.assertIn('retain_status_information', first)
        self.assertIn("2 host(s) want something else, like 'h1' in ", first)
        self.assertIn('merge_host_contacts', second)
        self.assertIn("1 service(s) want something else, like 's1' in ", second)

    def test_ini_file(self):
        class SomeDaemon(Daemon):
            def __init__(self, config_file):
                self.config_file = config_file

        path = os.path.join(os.path.dirname(self.write_conf('')), 'some.ini')
        for text, names in (('spare=0\nhttp_backend=auto\nhard_ssl_name_check=0', []),
                            ('spare=1\nhttp_backend=cherrypy\nhard_ssl_name_check=1',
                             ['spare', 'http_backend', 'hard_ssl_name_check'])):
            with open(path, 'w', encoding='utf-8') as fd:
                fd.write('[daemon]\n%s\n' % text)
            with self.assertLogs('Shinken', logging.WARNING) as logs:
                logging.getLogger('Shinken').warning('start')
                SomeDaemon(path).parse_config_file()
            self.assertEqual(len(names), len(logs.output) - 1, logs.output)
            for name, line in zip(names, logs.output[1:]):
                self.assertIn('The parameter %s of %s has no effect' % (name, path), line)


if __name__ == '__main__':
    unittest.main()
