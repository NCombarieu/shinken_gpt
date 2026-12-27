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

import socket
import threading
import time
import traceback

from shinken.log import logger


DEFAULT_STATSD_TYPES = ('system', 'object', 'queue', 'perf')

# Seconds between two looks for the address of the statsd server
RESOLUTION_INTERVAL = 60


class Stats(object):
    def __init__(self):
        self.name = ''
        self.type = ''
        self.app = None
        self.statsd_host = 'localhost'
        self.statsd_port = 8125
        self.statsd_prefix = 'shinken'
        self.statsd_enabled = False
        self.statsd_interval = 5
        self.statsd_types = DEFAULT_STATSD_TYPES
        self.statsd_pattern = None
        self.statsd_sock = None
        # None: nothing is sent
        self.statsd_addr = None
        self.statsd_problem = ''
        self.next_resolution = 0
        self.name_cache = {}
        self.wake_up_harvester = threading.Event()


    def launch_harvester_thread(self):
        self.harvester_thread = threading.Thread(None, target=self.harvester,
                                                 name='stats-harvester')
        self.harvester_thread.daemon = True
        self.harvester_thread.start()

    def register(self, app, name, _type, statsd_host='localhost', statsd_port=8125,
                 statsd_prefix='shinken', statsd_enabled=False, statsd_interval=5,
                 statsd_types=None, statsd_pattern=None):
        self.app = app
        self.name = name
        self.type = _type
        self.statsd_host = statsd_host
        self.statsd_port = statsd_port
        self.statsd_prefix = statsd_prefix
        self.statsd_enabled = statsd_enabled
        self.statsd_interval = statsd_interval
        self.statsd_types = DEFAULT_STATSD_TYPES
        if statsd_types is not None:
            self.statsd_types = [t.strip() for t in statsd_types.split(",") if t.strip()]
        self.statsd_pattern = statsd_pattern or None
        self.name_cache = {}

        # The harvester thread looks for the address, see load_statsd
        self.statsd_addr = None
        self.statsd_problem = ''
        self.next_resolution = 0
        self.wake_up_harvester.set()


    # Let be crystal clear about why I don't use the statsd lib in python: it's crappy.
    # how guys did you fuck this up to this point? django by default for the conf?? really?...
    # So raw socket are far better here
    def load_statsd(self):
        """Look for the address of the statsd server.

        Only the harvester thread does it: a name server that does not answer
        would block the main loop of the daemon for a long time. It is done
        again from time to time, because the server may not be there yet or may
        come back with another address.
        """
        host, port = self.statsd_host, self.statsd_port
        try:
            if not 0 < port < 65536:
                raise ValueError('the port %s is not between 1 and 65535' % port)
            address = (socket.gethostbyname(host), port)
            if self.statsd_sock is None:
                sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
                # Better lose a metric than wait for a network that is down
                sock.setblocking(False)
                self.statsd_sock = sock
        except (OSError, ValueError) as exp:
            # Once by problem. An address found before is kept
            if str(exp) != self.statsd_problem:
                self.statsd_problem = str(exp)
                logger.error('Cannot send the metrics to the statsd server %s:%s: %s',
                             host, port, exp)
            return
        if (host, port) == (self.statsd_host, self.statsd_port):
            self.statsd_problem = ''
            self.statsd_addr = address


    # Calculates a complete metric name from prefix or pattern
    # Pattern has precedence on prefix if defined
    # As formatting may involve extra CPU, we cache the calculated metric
    # name to speed next calls.
    def get_metric_name(self, name):
        metric_name = self.name_cache.get(name)
        if metric_name is None:
            metric_name = self.build_metric_name(name)
            self.name_cache[name] = metric_name
        return metric_name


    def build_metric_name(self, name):
        pattern = self.statsd_pattern
        if pattern:
            try:
                return pattern.format(metric=name, name=self.name, service=self.type)
            except (LookupError, ValueError, TypeError, AttributeError) as exp:
                # Said once
                self.statsd_pattern = None
                logger.error("Failed to build metric name, check your statsd_pattern parameter "
                             "'%s' (%s: %s). statsd_prefix is used instead",
                             pattern, type(exp).__name__, exp)
        if self.statsd_prefix:
            return "%s.%s" % (self.statsd_prefix, name)
        return name


    # Sends a metric to statsd daemon
    def send_metric(self, k, value, unit, _type):
        # The harvester thread can change it in the meantime
        address = self.statsd_addr
        if not (self.statsd_enabled and address and self.name and _type in self.statsd_types):
            return
        packet = '%s:%s|%s' % (self.get_metric_name(k), value, unit)
        try:
            self.statsd_sock.sendto(packet.encode('utf-8'), address)
        except (OSError, UnicodeError):
            # cannot send? ok not a huge problem here and cannot
            # log because it will be far too verbose :p
            pass


    # Will increment a counter key
    def incr(self, k, v, t):
        self.send_metric(k, int(v), 'c', t)


    # Will send a gauge value
    def gauge(self, k, v, t):
        # Some are under 1, like the latency in seconds of the checks
        self.send_metric(k, round(v, 3), 'g', t)


    # Will increment a timer key, if None, start at 0
    def timing(self, k, v, t):
        # beware, we are sending ms here, v is in s
        self.send_metric(k, int(v * 1000), 'ms', t)


    def harvester(self):
        while True:
            try:
                if self.statsd_enabled:
                    if self.statsd_addr is None or time.monotonic() >= self.next_resolution:
                        self.next_resolution = time.monotonic() + RESOLUTION_INTERVAL
                        self.load_statsd()
                    self.send_internal_metrics()
            except Exception as e:
                logger.error("Harvester: %s", str(e))
                logger.debug(traceback.format_exc())
            self.wake_up_harvester.wait(max(1, self.statsd_interval))
            self.wake_up_harvester.clear()


    def send_internal_metrics(self):
        # During daemon config load operation, some attributes may not
        # have been initialized when we query the metrics, so we
        # ignore AttributeError.
        try:
            metrics = self.app.get_internal_metrics()
        except AttributeError:
            return
        for (name, val, _type) in metrics:
            self.gauge(name, val, _type)


statsmgr = Stats()
