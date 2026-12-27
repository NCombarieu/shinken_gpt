#!/usr/bin/env python3
# -*- coding: utf-8 -*-

# Copyright (C) 2009-2014:
#    Gabes Jean, naparuba@gmail.com
#    Gerhard Lausser, Gerhard.Lausser@consol.de
#    Gregory Starck, g.starck@gmail.com
#    Hartmut Goebel, h.goebel-consult.de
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

import os
import re
import traceback

from shinken.objects.item import Item, Items
from shinken.property import BoolProp, StringProp
from shinken.log import logger
from shinken.trigger_functions import objs, trigger_functions, set_value
from shinken.util import read_text_file


class Trigger(Item):
    id = 1  # zero is always special in database, so we do not take risk here
    my_type = 'trigger'

    properties = Item.properties.copy()
    properties.update({'trigger_name': StringProp(fill_brok=['full_status']),
                       'code_src': StringProp(default='', fill_brok=['full_status']),
                       })

    running_properties = Item.running_properties.copy()
    running_properties.update({'code_bin': StringProp(default=None),
                               'trigger_broker_raise_enabled': BoolProp(default=False)
                               })

    # For debugging purpose only (nice name)
    def get_name(self):
        try:
            return self.trigger_name
        except AttributeError:
            return 'UnnamedTrigger'

    def compile(self):
        # The name is what a traceback shows
        self.code_bin = compile(self.code_src, "<trigger %s>" % self.trigger_name, "exec")

    # ctx is the object we are evaluating the code. In the code
    # it will be "self".
    def eval(myself, ctx):
        # Only one namespace: with separate locals, the functions, lambdas and
        # generator expressions of the trigger do not see "self" nor its variables.
        # The names of this module (re, logger...) are given for the old triggers.
        namespace = dict(globals())
        namespace['self'] = ctx
        namespace.update(trigger_functions)

        try:
            exec(myself.code_bin, namespace)
        except Exception as err:
            set_value(ctx, "UNKNOWN: Trigger error: %s" % err, "", 3)
            logger.error('%s Trigger %s failed: %s ; '
                         '%s' % (ctx.host_name, myself.trigger_name, err, traceback.format_exc()))

    def __getstate__(self):
        return {'trigger_name': self.trigger_name,
                'code_src': self.code_src,
                'trigger_broker_raise_enabled': self.trigger_broker_raise_enabled}

    def __setstate__(self, d):
        self.trigger_name = d['trigger_name']
        self.code_src = d['code_src']
        self.trigger_broker_raise_enabled = d['trigger_broker_raise_enabled']


class Triggers(Items):
    name_property = "trigger_name"
    inner_class = Trigger

    # We will dig into the path and load all .trig files. onerror: see os.walk()
    def load_file(self, path, onerror=None):
        # Now walk for it
        for root, dirs, files in os.walk(path, onerror=onerror):
            dirs.sort()
            for file in sorted(files):
                if re.search(r"\.trig$", file):
                    p = os.path.join(root, file)
                    try:
                        buf = read_text_file(p)
                    except OSError as exp:
                        logger.error("Cannot open trigger file '%s' for reading: %s", p, exp)
                        # ok, skip this one
                        continue
                    self.create_trigger(buf, file[:-5], "in %s" % p)

    def create_trigger(self, src, name, source=None):
        """Create a trigger from its code, and report the code that is not valid.

        :param src:    the code
        :param name:   the name of the trigger
        :param source: where the code comes from, for the administrator. The name
                       of the trigger by default
        """
        # Ok, go compile the code
        t = Trigger({'trigger_name': name, 'code_src': src})
        try:
            t.compile()
        except (SyntaxError, ValueError) as exp:  # ValueError: a null character
            err = "the code of the trigger %s is not valid Python 3, line %s: %s" % \
                  (source or name, getattr(exp, 'lineno', None) or '?', getattr(exp, 'msg', exp))
            # The services of one definition have the same trigger
            if err not in self.configuration_errors:
                self.configuration_errors.append(err)
        # Ok, add it
        self[t.id] = t
        return t

    def compile(self):
        for i in self:
            i.compile()

    def load_objects(self, conf):
        global objs
        objs['hosts'] = conf.hosts
        objs['services'] = conf.services
