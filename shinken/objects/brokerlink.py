#!/usr/bin/env python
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

from shinken.objects.satellitelink import SatelliteLink, SatelliteLinks
from shinken.property import IntegerProp, StringProp
from shinken.http_client import HTTPExceptions


class BrokerLink(SatelliteLink):
    """TODO: Add some comment about this class for the doc"""
    id = 0
    my_type = 'broker'
    properties = SatelliteLink.properties.copy()
    properties.update({
        'broker_name': StringProp(fill_brok=['full_status'], to_send=True),
        'port': IntegerProp(default=7772, fill_brok=['full_status']),
        'broks_batch': IntegerProp(default=0, fill_brok=['full_status'], to_send=True),
        'harakiri_threshold': StringProp(default=None, fill_brok=['full_status'], to_send=True),
    })

    # When the arbiter gave it the state of all the daemons (time.monotonic), None if it does
    # not have them
    daemons_sent_at = None

    def put_conf(self, conf):
        # Maybe it needs one because it was restarted
        self.daemons_sent_at = None
        return super().put_conf(conf)

    def get_name(self):
        return self.broker_name

    def register_to_my_realm(self):
        self.realm.brokers.append(self)

    # The broker keeps the objects of this configuration, but it must not ask broks to
    # its scheduler any more
    def scheduler_is_down(self, sched_id):
        try:
            with self.connection() as con:
                con.get('scheduler_is_down', {'sched_id': sched_id})
            return True
        except HTTPExceptions:
            return False


class BrokerLinks(SatelliteLinks):
    """TODO: Add some comment about this class for the doc"""
    name_property = "broker_name"
    inner_class = BrokerLink
