#!/usr/bin/env python
# -*- coding: utf-8 -*-

# Copyright (C) 2009-2014:
#     Gabes Jean, naparuba@gmail.com
#     Gerhard Lausser, Gerhard.Lausser@consol.de
#     Gregory Starck, g.starck@gmail.com
#     Hartmut Goebel, h.goebel@goebel-consult.de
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

import time
from contextlib import contextmanager

from shinken.safepickle import SafeUnpickler
from shinken.util import get_obj_name_two_args_and_void
from shinken.objects.item import Item, Items
from shinken.property import BoolProp, IntegerProp, StringProp, ListProp, DictProp, AddrProp
from shinken.log import logger
from shinken.http_client import (HTTPAbandoned, HTTPClient, HTTPExceptions, HTTPNobodyThere,
                                 HTTPSecretRefused)




class SatelliteLink(Item):
    """SatelliteLink is a common Class for link to satellite for
    Arbiter with Conf Dispatcher.

    """
    # id = 0 each Class will have it's own id

    # A daemon that does not answer blocks us for the timeout of the request. We do
    # not talk to it again before some time, this number of times what we have lost
    REST_FACTOR = 5
    # The ones that are dead are tried again after this number of seconds, or more
    # if they cost us time
    DEAD_CHECK_INTERVAL = 5
    DEAD_REST_FACTOR = 20

    # About the last failures. This is not sent to the other daemons
    # The last ping was refused: nobody listens
    nobody_there = False
    # It answers, but refuses our shared secret since this time.monotonic(): it does
    # nothing for us
    secret_refused_since = None
    # Seconds between two attempts to ping it, if it is dead
    dead_check_interval = DEAD_CHECK_INTERVAL
    # When it can be asked something again (time.monotonic)
    rest_until = 0.0

    properties = Item.properties.copy()
    properties.update({
        'address':         StringProp(default='localhost', fill_brok=['full_status']),
        'timeout':         IntegerProp(default=3, fill_brok=['full_status']),
        'data_timeout':    IntegerProp(default=120, fill_brok=['full_status']),
        'check_interval':  IntegerProp(default=60, fill_brok=['full_status']),
        'max_check_attempts': IntegerProp(default=3, fill_brok=['full_status']),
        'spare':              BoolProp(default=False, fill_brok=['full_status']),
        'manage_sub_realms':  BoolProp(default=True, fill_brok=['full_status']),
        'manage_arbiters':    BoolProp(default=False, fill_brok=['full_status'], to_send=True),
        'modules':            ListProp(default=[''], to_send=True, split_on_coma=True),
        'polling_interval':   IntegerProp(default=1, fill_brok=['full_status'], to_send=True),
        'use_timezone':       StringProp(default='NOTSET', to_send=True),
        'realm':              StringProp(default='', fill_brok=['full_status'],
                                         brok_transformation=get_obj_name_two_args_and_void),
        'satellitemap':       DictProp(default={}, elts_prop=AddrProp, to_send=True, override=True),
        'use_ssl':             BoolProp(default=False, fill_brok=['full_status']),
        'hard_ssl_name_check': BoolProp(default=True, fill_brok=['full_status']),
        'passive':             BoolProp(default=False, fill_brok=['full_status'], to_send=True),
    })

    running_properties = Item.running_properties.copy()
    running_properties.update({
        'con':                  StringProp(default=None),
        'alive':                BoolProp(default=True, fill_brok=['full_status']),
        'broks':                StringProp(default=[]),

        # the number of failed attempt
        'attempt':              StringProp(default=0, fill_brok=['full_status']),

        # can be network ask or not (dead or check in timeout or error)
        'reachable':            BoolProp(default=False, fill_brok=['full_status']),
        'last_check':           IntegerProp(default=0, fill_brok=['full_status']),
        'managed_confs':        StringProp(default={}),
    })

    def __init__(self, *args, **kwargs):
        super(SatelliteLink, self).__init__(*args, **kwargs)

        self.arb_satmap = {'address': '0.0.0.0', 'port': 0}
        if hasattr(self, 'address'):
            self.arb_satmap['address'] = self.address
        if hasattr(self, 'port'):
            try:
                self.arb_satmap['port'] = int(self.port)
            except Exception:
                pass


    def set_arbiter_satellitemap(self, satellitemap):
        """
            arb_satmap is the satellitemap in current context:
                - A SatelliteLink is owned by an Arbiter
                - satellitemap attribute of SatelliteLink is the map
                  defined IN THE satellite configuration
                  but for creating connections, we need the have the satellitemap of the Arbiter
        """
        self.arb_satmap = {'address': self.address, 'port': self.port, 'use_ssl': self.use_ssl,
                           'hard_ssl_name_check': self.hard_ssl_name_check}
        self.arb_satmap.update(satellitemap)


    def get_new_connection(self):
        return HTTPClient(address=self.arb_satmap['address'], port=self.arb_satmap['port'],
                          timeout=self.timeout, data_timeout=self.data_timeout,
                          use_ssl=self.use_ssl,
                          strong_ssl=self.hard_ssl_name_check
                          )


    def create_connection(self):
        self.con = self.get_new_connection()
        self.uri = self.con.uri


    # Give a connection to the daemon, for a request or a few ones. A failure is
    # raised, after we took note of the time it cost
    @contextmanager
    def connection(self):
        start = time.monotonic()
        if self.con is None:
            self.create_connection()
        try:
            yield self.con
        except HTTPAbandoned:
            # We stopped waiting for it: this tells nothing about it
            self.con = None
            raise
        except HTTPExceptions:
            self.con = None
            lost = time.monotonic() - start
            # A refusal costs nothing
            if lost > 0.1:
                self.rest_until = start + lost + min(self.check_interval, self.REST_FACTOR * lost)
            self.dead_check_interval = min(
                self.check_interval, max(self.DEAD_CHECK_INTERVAL, self.DEAD_REST_FACTOR * lost))
            raise


    # Is it worth to ask it something now? For what is done at each turn: there will
    # be another one soon
    def is_available(self):
        return (self.alive and self.secret_refused_since is None
                and time.monotonic() >= self.rest_until)


    def put_conf(self, conf):
        try:
            with self.connection() as con:
                con.get('ping')
                con.post('put_conf', {'conf': conf}, wait='long')
            return True
        except HTTPExceptions as exp:
            logger.error("Failed sending configuration for %s: %s", self.get_name(), str(exp))
            return False


    # Get and clean all of our broks
    def get_all_broks(self):
        res = self.broks
        self.broks = []
        return res


    # Set alive, reachable, and reset attempts.
    # If we change state, raise a status brok update
    def set_alive(self):
        was_alive = self.alive
        self.alive = True
        self.attempt = 0
        self.reachable = True
        self.rest_until = 0.0

        # We came from dead to alive
        # so we must add a brok update
        if not was_alive:
            b = self.get_update_status_brok()
            self.broks.append(b)


    def set_dead(self):
        was_alive = self.alive
        self.alive = False
        self.con = None
        # Someone else will manage them
        self.managed_confs = {}

        # We are dead now. Must raise
        # a brok to say it
        if was_alive:
            logger.warning("Setting the satellite %s to a dead state.", self.get_name())
            b = self.get_update_status_brok()
            self.broks.append(b)


    # Go in reachable=False and add a failed attempt
    # if we reach the max, go dead
    def add_failed_check_attempt(self, reason=''):
        self.reachable = False
        self.attempt += 1
        self.attempt = min(self.attempt, self.max_check_attempts)
        # Don't need to warn again and again if the satellite is already dead
        if self.alive:
            logger.warning("Add failed attempt to %s (%d/%d) %s",
                           self.get_name(), self.attempt, self.max_check_attempts, reason)

        # check when we just go HARD (dead)
        if self.attempt == self.max_check_attempts:
            self.set_dead()


    # Update satellite info each self.check_interval seconds
    # so we smooth arbiter actions for just useful actions
    # and not cry for a little timeout.
    # But if nobody listens on its port, it is dead or it restarts: the next
    # attempts are done at once, there is no slow answer to wait for. Same thing if it
    # refuses our secret: it was restarted without the good one.
    # And we do not wait so long to see that a dead one is back.
    def update_infos(self):
        # First look if it's not too early to ping
        now = time.time()
        since_last_check = now - self.last_check
        if not self.alive:
            interval = min(self.check_interval, self.dead_check_interval)
        elif self.nobody_there or self.secret_refused_since is not None:
            interval = 0
        else:
            interval = self.check_interval
        # It can be negative, if someone changed the time of the system
        if 0 <= since_last_check < interval:
            return

        self.last_check = now

        # We ping and update the managed list
        self.ping()
        if self.reachable:
            self.update_managed_list()

        # Update the state of this element
        b = self.get_update_status_brok()
        self.broks.append(b)


    # The elements just got a new conf_id, we put it in our list
    # because maybe the satellite is too busy to answer now
    def known_conf_managed_push(self, cfg_id, push_flavor):
        self.managed_confs[cfg_id] = push_flavor


    def ping(self):
        logger.debug("Pinging %s", self.get_name())
        self.nobody_there = False
        try:
            with self.connection() as con:
                r = con.get('ping')
                # It answers this to anybody, but does it take our orders?
                if r == 'pong':
                    con.get('get_running_id')
        except HTTPAbandoned:
            return
        except HTTPExceptions as exp:
            self.nobody_there = isinstance(exp, HTTPNobodyThere)
            if not isinstance(exp, HTTPSecretRefused):
                self.secret_refused_since = None
            elif self.secret_refused_since is None:
                self.secret_refused_since = time.monotonic()
            self.add_failed_check_attempt(reason=str(exp))
            return
        self.secret_refused_since = None
        # Should return us pong string
        if r == 'pong':
            self.set_alive()
        else:
            self.add_failed_check_attempt(reason='it answered %.200r' % r)


    def wait_new_conf(self):
        try:
            with self.connection() as con:
                con.get('wait_new_conf')
            return True
        except HTTPExceptions:
            return False


    # To know if the satellite have a conf (magic_hash = None)
    # OR to know if the satellite have THIS conf (magic_hash != None)
    # Magic_hash is for arbiter check only
    # Return None if we do not know
    def have_conf(self, magic_hash=None):
        args = {} if magic_hash is None else {'magic_hash': magic_hash}
        return self.ask_boolean('have_conf', args)


    # To know if a receiver got a conf or not. None if we do not know
    def got_conf(self):
        return self.ask_boolean('got_conf', {})


    def ask_boolean(self, path, args):
        try:
            with self.connection() as con:
                r = con.get(path, args)
        except HTTPExceptions:
            return None
        # Protect against bad return
        return r if isinstance(r, bool) else None


    def remove_from_conf(self, sched_id):
        try:
            with self.connection() as con:
                con.get('remove_from_conf', {'sched_id': sched_id})
            return True
        except HTTPExceptions:
            return False


    # Ask what the satellite really manages. If we do not know, we keep what we
    # knew: a timeout or a strange answer is not a reason to give its job to
    # someone else. If it lasts, the ping will tell that it is dead.
    def update_managed_list(self):
        try:
            with self.connection() as con:
                tab = con.get('what_i_managed')
        except HTTPExceptions as exp:
            logger.debug("[%s] No answer to what_i_managed: %s", self.get_name(), exp)
            return

        try:
            # Ok protect against json that is changing keys as string instead of int
            self.managed_confs = {int(k): int(v) for (k, v) in tab.items()}
        except (AttributeError, TypeError, ValueError):
            logger.warning("[%s] Malformed answer to what_i_managed, I ignore it: %.200r",
                           self.get_name(), tab)


    # Return True if the satellite said to managed a configuration
    def do_i_manage(self, cfg_id, push_flavor):
        # If not even the cfg_id in the managed_conf, bail out
        if cfg_id not in self.managed_confs:
            return False
        # maybe it's in but with a false push_flavor. check it :)
        return self.managed_confs[cfg_id] == push_flavor


    def push_broks(self, broks):
        try:
            with self.connection() as con:
                # Always do a simple ping to avoid a LOOOONG lock
                con.get('ping')
                con.post('push_broks', {'broks': broks}, wait='long')
            return True
        except HTTPExceptions:
            return False


    def get_external_commands(self):
        try:
            with self.connection() as con:
                con.get('ping')
                tab = con.get('get_external_commands', wait='long')
            # get_external_commands returns a plain list server-side (no
            # base64/zlib framing like get_broks uses) so HTTPClient.get()
            # hands back raw pickle bytes here. str(tab) on Python 3 bytes
            # just mangled them and made this call always fail silently
            # into the bare except below.
            tab = SafeUnpickler.loads(tab)
            # Protect against bad return
            if not isinstance(tab, list):
                self.con = None
                return []
            return tab
        except HTTPExceptions:
            return []
        except AttributeError:
            self.con = None
            return []
        except Exception:
            self.con = None
            return []


    def prepare_for_conf(self):
        self.cfg = {'global': {}, 'schedulers': {}, 'arbiters': {}}
        properties = self.__class__.properties
        for prop, entry in properties.items():
            if entry.to_send:
                self.cfg['global'][prop] = getattr(self, prop)
        cls = self.__class__
        # Also add global values
        self.cfg['global']['statsd_host'] = cls.statsd_host
        self.cfg['global']['statsd_port'] = cls.statsd_port
        self.cfg['global']['statsd_prefix'] = cls.statsd_prefix
        self.cfg['global']['statsd_enabled'] = cls.statsd_enabled
        self.cfg['global']['statsd_interval'] = cls.statsd_interval
        self.cfg['global']['statsd_types'] = cls.statsd_types
        self.cfg['global']['statsd_pattern'] = cls.statsd_pattern


    # Some parameters for satellites are not defined in the satellites conf
    # but in the global configuration. We can pass them in the global
    # property
    def add_global_conf_parameters(self, params):
        for prop in params:
            self.cfg['global'][prop] = params[prop]


    def get_my_type(self):
        return self.__class__.my_type


    # Here for poller and reactionner. Scheduler have its own function
    def give_satellite_cfg(self):
        return {'port': self.port,
                'address': self.address,
                'use_ssl': self.use_ssl,
                'hard_ssl_name_check': self.hard_ssl_name_check,
                'name': self.get_name(),
                'instance_id': self.id,
                'active': True,
                'passive': self.passive,
                'poller_tags': getattr(self, 'poller_tags', []),
                'reactionner_tags': getattr(self, 'reactionner_tags', []),
                }


    # Call by pickle for dataify the downtime
    # because we DO NOT WANT REF in this pickleisation!
    def __getstate__(self):
        cls = self.__class__
        # id is not in *_properties
        res = {'id': self.id}
        for prop in cls.properties:
            if prop != 'realm':
                if hasattr(self, prop):
                    res[prop] = getattr(self, prop)
        for prop in cls.running_properties:
            if prop != 'con':
                if hasattr(self, prop):
                    res[prop] = getattr(self, prop)
        return res

    # Inverted function of getstate
    def __setstate__(self, state):
        cls = self.__class__

        self.id = state['id']
        for prop in cls.properties:
            if prop in state:
                setattr(self, prop, state[prop])
        for prop in cls.running_properties:
            if prop in state:
                setattr(self, prop, state[prop])
        # con needs to be explicitly set:
        self.con = None


class SatelliteLinks(Items):
    """Please Add a Docstring to describe the class here"""

    # name_property = "name"
    # inner_class = SchedulerLink

    # We must have a realm property, so we find our realm
    def linkify(self, realms, modules):
        self.linkify_s_by_p(realms)
        self.linkify_s_by_plug(modules)

    def linkify_s_by_p(self, realms):
        for s in self:
            p_name = s.realm.strip()
            # If no realm name, take the default one
            if p_name == '':
                p = realms.get_default()
                s.realm = p
            else:  # find the realm one
                p = realms.find_by_name(p_name)
                s.realm = p
            # Check if what we get is OK or not
            if p is not None:
                s.register_to_my_realm()
            else:
                err = "The %s %s got a unknown realm '%s'" % \
                      (s.__class__.my_type, s.get_name(), p_name)
                s.configuration_errors.append(err)
