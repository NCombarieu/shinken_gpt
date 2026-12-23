#!/usr/bin/python

# -*- coding: utf-8 -*-

# Copyright (C) 2009-2014:
#    Gabes Jean, naparuba@gmail.com
#    Gerhard Lausser, Gerhard.Lausser@consol.de
#    Gregory Starck, g.starck@gmail.com
#    Hartmut Goebel, h.goebel@goebel-consult.de
#
# This file is part of Shinken.
#
# Shinken is free software: you can redistribute it and/or modify
# it under the terms of the GNU Affero General Public License as published by
# the Free Software Foundation, either version 3 of the License, or
# (at your option) any later version.
#
# Shinken is distributed in the hope that it will be useful,
# but WITHOUT ANY WARRANTY; without even the implied warranty of
# MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
# GNU Affero General Public License for more details.
#
# You should have received a copy of the GNU Affero General Public License
# along with Shinken.  If not, see <http://www.gnu.org/licenses/>.



import sys
import os
import re
import time
import random
# Always initialize random...
random.seed(time.time())
try:
    import uuid
except ImportError:
    uuid = None

try:
    from pymongo import MongoClient
except ImportError:
    MongoClient = None

from shinken.log import logger
from shinken.objects import *
from shinken.objects.config import Config
from shinken.macroresolver import MacroResolver
from shinken.modulesmanager import ModulesManager



def get_uuid(self):
    if uuid:
        return uuid.uuid1().hex
    # Ok for old python like 2.4, we will lie here :)
    return int(random.random() * sys.maxsize)


# Look if the name is a IPV4 address or not
def is_ipv4_addr(name):
    p = r"^([01]?\d\d?|2[0-4]\d|25[0-5])" \
        r"\.([01]?\d\d?|2[0-4]\d|25[0-5])" \
        r"\.([01]?\d\d?|2[0-4]\d|25[0-5])\.([01]?\d\d?|2[0-4]\d|25[0-5])$"
    return (re.match(p, name) is not None)



# What the runners write comes from the network: names of the DNS, banners, shares...
# Anybody can choose them, so they are filtered before they go in the command line
# of the next runner, in the name of a file or in a configuration file.

def clean_value(value):
    """Make a discovered value safe for a command line and a configuration file."""
    value = MacroResolver().clean_output(value)
    # Whatever illegal_macro_output_chars is: no macro, no comment, no end of
    # definition and no continuation line
    value = re.sub(r'[$;{}\\]', '', value)
    # A carriage return is a new line for the configuration
    return ''.join(c if c.isprintable() else ' ' for c in value).strip()


def clean_name(name):
    """Make a discovered host name safe, void if nothing remains of it."""
    # -name would be an option for the next runner, and .. is a directory
    return re.sub(r'[^\w .:@/-]', '', clean_value(name)).lstrip(' .-/')


def get_host_name(name, strip_fqdn):
    """The name of the host in the configuration, void if nothing remains of it."""
    name = name.strip()
    # We can choose to keep only the basename of the nameid, so strip the fqdn
    # But not if it's a plain ipv4 addr
    if strip_fqdn and not is_ipv4_addr(name):
        name = name.split('.', 1)[0]
    return clean_name(name)


def get_file_name(name):
    """The name of the file, or of the directory, of an object."""
    return name.replace('/', '_')


def parse_disco_line(line, strip_fqdn):
    """Cut a "name::key=value" line in (name, key, value).

    The name is None if there is nothing to read in the line, and the key is None if
    there is only a name.
    """
    name, sep, data = line.partition('::')
    if not sep:
        return None, None, None
    name = get_host_name(name, strip_fqdn)
    if not name:
        print('Bad host name, I ignore the line %r' % line)
        return None, None, None
    key, sep, value = data.partition('=')
    key = key.strip()
    if sep and not re.match(r'[^\s$;{}#\\]+$', key):
        print('Bad key, I ignore the line %r' % line)
        sep = ''
    return name, key if sep else None, value.strip()


def split_values(value):
    """The elements of a value like "linux, http"."""
    # A list if the property is several times in the definition
    if isinstance(value, list):
        value = ','.join(value)
    return [elt.strip() for elt in value.split(',') if elt.strip()]


def apply_rules(props, rules):
    """Write in props the properties of the rules, one rule after the other.

    A property replaces the previous value, +property adds its elements to it, and
    -property removes them, after the ones that the rule adds.
    """
    for rule in rules:
        for (key, value) in rule.writing_properties.items():
            if key.startswith('+'):
                elts = split_values(props.get(key[1:], ''))
                elts.extend(elt for elt in split_values(value) if elt not in elts)
                props[key[1:]] = ','.join(elts)
            elif not key.startswith('-'):
                props[key] = ','.join(value) if isinstance(value, list) else value
        for (key, value) in rule.writing_properties.items():
            if key.startswith('-') and key[1:] in props:
                removed = split_values(value)
                elts = [elt for elt in split_values(props[key[1:]]) if elt not in removed]
                if elts:
                    props[key[1:]] = ','.join(elts)
                else:
                    del props[key[1:]]


class DiscoveredHost(object):
    my_type = 'host'  # we fake our type for the macro resolving

    macros = {
        'HOSTNAME':          'name',
    }

    def __init__(self, name, rules, runners, merge=False, first_level_only=False,
                 strip_fqdn=True, runners_timeout=3600):
        self.name = name
        self.data = {}
        # The names of the hosts of the configuration, known at the end
        self.parents = []
        self.rules = rules
        self.runners = runners
        self.merge = merge

        self.matched_rules = []
        self.launched_runners = []

        self.in_progress_runners = []
        self.properties = {}
        self.matching_datas = {}
        self.customs = {}
        self.first_level_only = first_level_only
        self.strip_fqdn = strip_fqdn
        self.runners_timeout = runners_timeout

    # In final phase, we keep only _ properties and
    # rule based one
    def update_properties(self, final_phase=False):
        d = {}
        for (k, v) in self.data.items():
            if k.startswith('_') or not final_phase:
                d[k] = clean_value(v)

        d['host_name'] = self.name
        # Set address directive if an ip exists
        if 'ip' in self.data:
            d['address'] = clean_value(self.data['ip'])
        if final_phase and self.parents:
            d['parents'] = ','.join(self.parents)

        self.matched_rules.sort(key=lambda rule: rule.discoveryrule_order)
        # The rules of the services are for their own files
        apply_rules(d, [r for r in self.matched_rules if r.creation_type == 'host'])

        self.properties = d
        print('Update our properties', self.name, d)

        # The filters of the runners, like the ones of the rules, are for the data as
        # they were discovered
        self.matching_datas = dict(d)
        for (k, v) in self.data.items():
            if d.get(k) == clean_value(v):
                self.matching_datas[k] = v

        # For macro-resolving, we should have our macros too
        self.customs = {}
        for (k, v) in self.properties.items():
            self.customs['_' + k.upper()] = v


    # Manager ask us our properties for the configuration, so
    # we keep only rules properties and _ ones
    def get_final_properties(self):
        self.update_properties(final_phase=True)
        return self.properties


    def get_to_run(self):
        self.in_progress_runners = []

        if self.first_level_only:
            return

        for r in self.runners:
            # If we already launched it, we don't want it :)
            if r in self.launched_runners:
                print('Sorry', r.get_name(), 'was already launched')
                continue
            # First level discovery are for large scan, so not for here
            if r.is_first_level():
                print('Sorry', r.get_name(), 'is first level')
                continue
            # And of course it must match our data
            is_matching = r.is_matching_disco_datas(self.matching_datas)
            print('Is ', r.get_name(), 'matching??', is_matching)
            if is_matching:
                self.in_progress_runners.append(r)



    def need_to_run(self):
        return len(self.in_progress_runners) != 0



    # Now we try to match all our hosts with the rules
    def match_rules(self):
        print('And our data?', self.data)
        for r in self.rules:
            # If the rule was already successfully for this host, skip it
            if r in self.matched_rules:
                print('We already apply the rule', r.get_name(), 'for the host', self.name)
                continue
            print('Looking for match with a new rule', r.get_name(), 'for the host', self.name)
            if r.is_matching_disco_datas(self.data):
                self.matched_rules.append(r)
                print("Generating a new rule", self.name, r.writing_properties)
        self.update_properties()



    def read_disco_buf(self, buf):
        print('Read buf in', self.name)
        for l in buf.split('\n'):
            name, key, value = parse_disco_line(l, self.strip_fqdn)
            if name is None:
                continue

            # Maybe it's not me?
            if name != self.name:
                if not self.merge:
                    print('Bad data for me? I bail out data!')
                    continue
                print("Bad data for me? Let's switch !")
                self.name = name

            if key is not None:
                print("INNER -->", name, key, value)
                self.data[key] = value


    def launch_runners(self):
        for r in self.in_progress_runners:
            print("I", self.name, " is launching", r.get_name(),
                  "with a %d seconds timeout" % self.runners_timeout)
            r.launch(timeout=self.runners_timeout, ctx=[self])
            self.launched_runners.append(r)


    def wait_for_runners_ends(self):
        all_ok = False
        while not all_ok:
            print('Loop wait runner for', self.name)
            all_ok = True
            for r in self.in_progress_runners:
                if not r.is_finished():
                    # print "Check finished of", r.get_name()
                    r.check_finished()
                b = r.is_finished()
                if not b:
                    # print r.get_name(), "is not finished"
                    all_ok = False
            time.sleep(0.1)


    def get_runners_outputs(self):
        for r in self.in_progress_runners:
            if r.is_finished():
                print('Get output', self.name, r.discoveryrun_name, r.current_launch)
                if r.current_launch.exit_status != 0:
                    print("Error on run")
        raw_disco_data = '\n'.join(r.get_output() for r in self.in_progress_runners
                                   if r.is_finished())
        if len(raw_disco_data) != 0:
            print("Got Raw disco data", raw_disco_data)
        else:
            print("Got no data!")
            for r in self.in_progress_runners:
                print("DBG", r.current_launch)
        # Now get the data for me :)
        self.read_disco_buf(raw_disco_data)


class DiscoveryManager:
    def __init__(self, path, macros, overwrite, runners, output_dir=None,
                 dbmod='', db_direct_insert=False, only_new_hosts=False,
                 backend=None, modules_path='', merge=False, conf=None, first_level_only=False):
        # i am arbiter-like
        self.log = logger
        self.overwrite = overwrite
        self.runners = runners
        self.output_dir = output_dir
        self.dbmod = dbmod
        self.db_direct_insert = db_direct_insert
        self.only_new_hosts = only_new_hosts
        self.log.load_obj(self)
        self.merge = merge
        self.config_files = [path]
        # For specific backend, to override the classic file/db behavior
        self.backend = backend
        self.modules_path = modules_path
        self.first_level_only = first_level_only

        if not conf:
            self.conf = Config()


            buf = self.conf.read_config(self.config_files)

            # Add macros on the end of the buf so they will
            # overwrite the resource.cfg ones
            for (m, v) in macros:
                buf += '\n$%s$=%s\n' % (m, v)

            raw_objects = self.conf.read_config_buf(buf)
            self.conf.create_objects_for_type(raw_objects, 'arbiter')
            self.conf.create_objects_for_type(raw_objects, 'module')
            self.conf.early_arbiter_linking()
            self.conf.create_objects(raw_objects)
            self.conf.linkify_templates()
            self.conf.apply_inheritance()
            self.conf.explode()
            self.conf.apply_implicit_inheritance()
            self.conf.fill_default()
            self.conf.remove_templates()
            self.conf.linkify()
            self.conf.apply_dependencies()
            self.conf.is_correct()
        else:
            self.conf = conf

        self.discoveryrules = self.conf.discoveryrules
        self.discoveryruns = self.conf.discoveryruns

        m = MacroResolver()
        m.init(self.conf)

        # Hash = name, and in it (key, value)
        self.disco_data = {}
        # Hash = name, and in it rules that apply
        self.disco_matches = {}

        self.init_database()
        self.init_backend()


    def add(self, obj):
        pass


    # The module of the configuration that an option names. Without it the results
    # would be lost, so do not begin.
    def find_module(self, name):
        for mod in self.conf.modules:
            if mod.get_name() == name:
                return mod
        print("ERROR : cannot find the module %s" % name)
        sys.exit(2)


    # We try to init the database connection
    def init_database(self):
        self.dbconnection = None
        self.db = None

        if not self.dbmod:
            return

        mod = self.find_module(self.dbmod)
        if MongoClient is None:
            print("ERROR : cannot use Mongodb database : please install the pymongo library")
            sys.exit(2)
        # Now try to connect
        try:
            self.dbconnection = MongoClient(mod.uri)
            self.dbconnection.server_info()
            self.db = self.dbconnection[mod.database]
        except Exception as exp:
            logger.error('Database init : %s', exp)
            sys.exit(2)
        print("Connection to Mongodb:%s is OK" % mod.database)


    # We try to init the backend if we got one
    def init_backend(self):
        if not self.backend or not isinstance(self.backend, str):
            return

        print("Doing backend init")
        mod = self.find_module(self.backend)
        self.modules_manager = ModulesManager('discovery',
                                              self.modules_path or self.conf.modules_dir, [])
        self.modules_manager.set_modules([mod])
        self.modules_manager.load_and_init()
        if not self.modules_manager.instances:
            print("ERROR : cannot load the module %s" % self.backend)
            sys.exit(2)
        self.backend = self.modules_manager.instances[0]
        print("We got our backend!", self.backend)



    def loop_discovery(self):
        still_loop = True
        i = 0
        while still_loop:
            i += 1
            print('\n')
            print('LOOP' * 10, i)
            still_loop = False
            for (name, dh) in self.disco_data.items():
                dh.update_properties()
                to_run = dh.get_to_run()
                print('Still to run for', name, to_run)
                if dh.need_to_run():
                    still_loop = True
                    dh.launch_runners()
                    dh.wait_for_runners_ends()
                    dh.get_runners_outputs()
                    dh.match_rules()



    def read_disco_buf(self):
        for l in self.raw_disco_data.split('\n'):
            name, key, value = parse_disco_line(l, self.conf.strip_idname_fqdn)
            if name is None:
                continue

            # Register the name
            if name not in self.disco_data:
                self.disco_data[name] = DiscoveredHost(name,
                                                       self.discoveryrules,
                                                       self.discoveryruns,
                                                       merge=self.merge,
                                                       first_level_only=self.first_level_only,
                                                       strip_fqdn=self.conf.strip_idname_fqdn,
                                                       runners_timeout=self.conf.runners_timeout)

            if key is not None:
                print("-->", name, key, value)
                self.disco_data[name].data[key] = value


    # Now we try to match all our hosts with the rules
    def match_rules(self):
        for (name, dh) in self.disco_data.items():
            for r in self.discoveryrules:
                # If the rule was already successfully for this host, skip it
                if r in dh.matched_rules:
                    print('We already apply the rule', r.get_name(), 'for the host', name)
                    continue
                if r.is_matching_disco_datas(dh.data):
                    dh.matched_rules.append(r)
                    if name not in self.disco_matches:
                        self.disco_matches[name] = []
                    self.disco_matches[name].append(r)
                    print("Generating", name, r.writing_properties)
            dh.update_properties()


    def is_allowing_runners(self, name):
        name = name.strip()

        # If we got no value, it's * by default
        if '*' in self.runners:
            return True

        # print self.runners
        # If we match the name, ok
        for r in self.runners:
            r_name = r.strip()
            # print "Look", r_name, name
            if r_name == name:
                return True

        # Not good, so not run this!
        return False


    # The other runners need the data of a host: loop_discovery() launches them
    def allowed_runners(self):
        return [r for r in self.discoveryruns
                if r.is_first_level() and self.is_allowing_runners(r.get_name())]


    def launch_runners(self):
        allowed_runners = self.allowed_runners()

        if len(allowed_runners) == 0:
            print("ERROR : there is no matching runners selected!")
            return

        for r in allowed_runners:
            print("I'm launching %s with a %d seconds timeout" %
                  (r.get_name(), self.conf.runners_timeout))
            r.launch(timeout=self.conf.runners_timeout)


    def wait_for_runners_ends(self):
        all_ok = False
        while not all_ok:
            '''
            all_ok = True
            for r in self.allowed_runners():
                if not r.is_finished():
                    #print "Check finished of", r.get_name()
                    r.check_finished()
                b = r.is_finished()
                if not b:
                    #print r.get_name(), "is not finished"
                    all_ok = False
            '''
            all_ok = self.is_all_ok()
            time.sleep(0.1)


    def is_all_ok(self):
        all_ok = True
        for r in self.allowed_runners():
            if not r.is_finished():
                # print "Check finished of", r.get_name()
                r.check_finished()
            b = r.is_finished()
            if not b:
                # print r.get_name(), "is not finished"
                all_ok = False
        return all_ok


    def get_runners_outputs(self):
        for r in self.allowed_runners():
            if r.is_finished():
                print(r.discoveryrun_name, r.current_launch)
                if r.current_launch.exit_status != 0:
                    print("Error on run")
        self.raw_disco_data = '\n'.join(r.get_output() for r in self.allowed_runners()
                                        if r.is_finished())
        if len(self.raw_disco_data) != 0:
            print("Got Raw disco data", self.raw_disco_data)
        else:
            print("Got no data!")
            for r in self.allowed_runners():
                print("DBG", r.current_launch)


    # Give to each host the parents that will be in the configuration: a host with an
    # unknown parent, or with itself as parent, would be refused.
    def link_parents(self):
        # With merge, a runner can give another name to a host
        final_names = {name: dh.name for (name, dh) in self.disco_data.items()}
        parents = {}
        for dh in self.disco_data.values():
            names = parents.setdefault(dh.name, [])
            for name in split_values(dh.data.get('parents', '')):
                name = get_host_name(name, self.conf.strip_idname_fqdn)
                name = final_names.get(name, name)
                if name in final_names.values() and name not in names and name != dh.name:
                    names.append(name)
        for dh in self.disco_data.values():
            dh.parents = parents[dh.name]


    # Write all configuration we've got
    def write_config(self):
        self.link_parents()
        # With merge, several entries can have the same final name: only keep the
        # first one, with the macros of the others
        hosts = {}
        for dh in self.disco_data.values():
            first = hosts.setdefault(dh.name, dh)
            if first is dh:
                continue
            print('Search same host to merge: %s' % dh.name)
            for (k, v) in dh.properties.items():
                if k.startswith('_') and first.properties.get(k) != v:
                    first.data[k] = ','.join(filter(None, (first.properties.get(k), v)))
                    print('Merged host macro:', k, first.data[k])
            first.update_properties()
        self.disco_data = hosts

        for name in self.disco_data:
            print("Writing", name, "configuration")
            self.write_host_config(name)
            self.write_service_config(name)


    # We search for all rules of type host, and we merge them
    def write_host_config(self, host):
        dh = self.disco_data[host]

        d = dh.get_final_properties()
        final_host = dh.name

        print("Will generate a host", d)
        # Maybe we do not got a directory output, but
        # a bdd one.
        if self.output_dir:
            self.write_host_config_to_file(final_host, d)

        # Maybe we want a database insert
        if self.db is not None:
            self.write_host_config_to_db(final_host, d)

        if self.backend:
            self.backend.write_host_config_to_db(final_host, d)

    # Will wrote all properties/values of d for the host
    # in the file
    def write_host_config_to_file(self, host, d):
        p = os.path.join(self.output_dir, get_file_name(host))
        print("Want to create host path", p)
        try:
            os.mkdir(p)
        except FileExistsError:
            pass
        except OSError as exp:
            print("Cannot create the directory '%s' : '%s'" % (p, exp))
            return
        cfg_p = os.path.join(p, get_file_name(host) + '.cfg')
        if os.path.exists(cfg_p) and not self.overwrite:
            print("The file '%s' already exists" % cfg_p)
            return

        buf = self.get_cfg_bufer(d, 'host')

        # Ok, we create it so (or overwrite)
        try:
            with open(cfg_p, 'w', encoding='utf-8') as fd:
                fd.write(buf)
        except OSError as exp:
            print("Cannot create the file '%s' : '%s'" % (cfg_p, exp))
            return


    # Generate all service for a host
    def write_service_config(self, host):
        srv_rules = {}
        dh = self.disco_data[host]
        for r in dh.matched_rules:
            if r.creation_type == 'service':
                if 'service_description' in r.writing_properties:
                    desc = r.writing_properties['service_description']
                    if desc not in srv_rules:
                        srv_rules[desc] = []
                    srv_rules[desc].append(r)

        # print "Generate services for", host
        # print srv_rules
        for (desc, rules) in srv_rules.items():
            d = {'service_description': desc, 'host_name': host}
            apply_rules(d, rules)
            print("Generating", desc, d)

            # Maybe we do not got a directory output, but
            # a bdd one.
            if self.output_dir:
                self.write_service_config_to_file(host, desc, d)


    # Will wrote all properties/values of d for the host
    # in the file
    def write_service_config_to_file(self, host, desc, d):
        p = os.path.join(self.output_dir, get_file_name(host))

        # The host conf should already exist
        cfg_host_p = os.path.join(p, get_file_name(host) + '.cfg')
        if not os.path.exists(cfg_host_p):
            print("No host configuration available, I bail out")
            return

        cfg_p = os.path.join(p, get_file_name(desc) + '.cfg')
        if os.path.exists(cfg_p) and not self.overwrite:
            print("The file '%s' already exists" % cfg_p)
            return

        buf = self.get_cfg_bufer(d, 'service')

        # Ok, we create it so (or overwrite)
        try:
            with open(cfg_p, 'w', encoding='utf-8') as fd:
                fd.write(buf)
        except OSError as exp:
            print("Cannot create the file '%s' : '%s'" % (cfg_p, exp))
            return


    # Create a define t { } with data in d
    def get_cfg_bufer(self, d, t):
        tab = ['define %s {' % t]
        for (key, value) in d.items():
            tab.append('  %s   %s' % (key, value))
        tab.append('}\n')
        return '\n'.join(tab)


    # Will wrote all properties/values of d for the host
    # in the database
    def write_host_config_to_db(self, host, d):
        table = None
        # Maybe we directly insert/enable the hosts,
        # or in the SkonfUI we want to go with an intermediate
        # table to select/enable only some
        if self.db_direct_insert:
            table = self.db.hosts
        else:
            table = self.db.discovered_hosts
        exists = table.count_documents({'host_name': host}) > 0
        if exists and not self.overwrite:
            print("The host '%s' already exists in the database table %s" % (host, table))
            return

        # It can be the same check if db_direct_insert but whatever
        if self.only_new_hosts:
            for t in [self.db.hosts, self.db.discovered_hosts]:
                if t.count_documents({'_id': host}) > 0:
                    print("This is not a new host on", self.db.hosts)
                    return

        print("Saving in database", d)
        d['_id'] = host
        d['_discovery_state'] = 'discovered'
        table.replace_one({'_id': host}, d, upsert=True)
        print("saved")
        del d['_id']
