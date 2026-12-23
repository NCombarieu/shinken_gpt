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

import copy
import itertools
import time

# Import all objects we will need
from shinken.objects.host import Host, Hosts
from shinken.objects.hostgroup import Hostgroup, Hostgroups
from shinken.objects.service import Service, Services
from shinken.objects.servicegroup import Servicegroup, Servicegroups
from shinken.objects.contact import Contact, Contacts
from shinken.objects.contactgroup import Contactgroup, Contactgroups
from shinken.objects.notificationway import NotificationWay, NotificationWays
from shinken.objects.timeperiod import Timeperiod, Timeperiods
from shinken.objects.command import Command, Commands
from shinken.objects.config import Config
from shinken.objects.schedulerlink import SchedulerLink, SchedulerLinks
from shinken.objects.reactionnerlink import ReactionnerLink, ReactionnerLinks
from shinken.objects.pollerlink import PollerLink, PollerLinks
from shinken.objects.brokerlink import BrokerLink, BrokerLinks
from shinken.objects.receiverlink import ReceiverLink, ReceiverLinks
from shinken.util import safe_print
from shinken.message import Message
from shinken.log import logger


# Class for a Regenerator. It will get broks, and "regenerate" real objects
# from them :)
class Regenerator(object):

    # What all_done_linking() builds aside, then publishes at once
    rebuilt = ('hosts', 'services', 'hostgroups', 'servicegroups', 'contactgroups',
               'contacts', 'notificationways', 'commands', 'timeperiods',
               'tags', 'services_tags')

    # Useless values of the contacts: the notification ways hold them
    skipped_contact_props = ('host_notification_commands', 'service_notification_commands',
                             'host_notification_period', 'service_notification_period')

    # At a reload a host can go from one scheduler to another. If its previous one is
    # the first to send its new objects, the host stays in this instance, that does not
    # exist, until all the schedulers have sent theirs, or for this number of seconds
    MOVING = -1
    RELOAD_TIME = 30

    def __init__(self):

        # Our Real datas
        self.configs = {}
        self.hosts = Hosts([])
        self.services = Services([])
        self.notificationways = NotificationWays([])
        self.contacts = Contacts([])
        self.hostgroups = Hostgroups([])
        self.servicegroups = Servicegroups([])
        self.contactgroups = Contactgroups([])
        self.timeperiods = Timeperiods([])
        self.commands = Commands([])
        self.schedulers = SchedulerLinks([])
        self.pollers = PollerLinks([])
        self.reactionners = ReactionnerLinks([])
        self.brokers = BrokerLinks([])
        self.receivers = ReceiverLinks([])
        # From now we only look for realms names
        self.realms = set()
        self.tags = {}
        self.services_tags = {}
        # Each instance sends all the groups, contacts, commands and timeperiods:
        # the ones that it sent last time, as (type, name)
        self.shared_names = {}

        # And in progress one
        self.inp_hosts = {}
        self.inp_services = {}
        self.inp_hostgroups = {}
        self.inp_servicegroups = {}
        self.inp_contactgroups = {}
        self.inp_shared_names = {}

        # The arbiter numbers all the hosts and services again at each reload: the
        # new ids of one scheduler can be the old ones of another one, that did not
        # reload yet. So we give them ids of our own
        self.new_ids = itertools.count(1)

        # When each instance sent all its objects, and when the hosts that are moving
        # will be deleted ones
        self.reload_dates = {}
        self.moving_until = None

        # Do not ask for full data resent too much: when we asked, for each instance
        self.asked_data = {}

        # Flag to say if our data came from the scheduler or not
        # (so if we skip *initial* broks)
        self.in_scheduler_mode = False

        # The Queue where to launch message, will be fill from the broker
        self.from_q = None


    # Load an external queue for sending messages
    def load_external_queue(self, from_q):
        self.from_q = from_q


    # If we are called from a scheduler it self, we load the data from it
    def load_from_scheduler(self, sched):
        # Ok, we are in a scheduler, so we will skip some useless
        # steps
        self.in_scheduler_mode = True

        # Go with the data creation/load
        c = sched.conf
        # Simulate a drop conf
        b = sched.get_program_status_brok()
        b.prepare()
        self.manage_program_status_brok(b)

        # Now we will lie and directly map our objects :)
        logger.debug("Regenerator::load_from_scheduler")
        self.hosts = c.hosts
        self.services = c.services
        self.notificationways = c.notificationways
        self.contacts = c.contacts
        self.hostgroups = c.hostgroups
        self.servicegroups = c.servicegroups
        self.contactgroups = c.contactgroups
        self.timeperiods = c.timeperiods
        self.commands = c.commands
        # We also load the realm
        for h in self.hosts:
            self.realms.add(h.realm)
            break



    # If we are in a scheduler mode, some broks are dangerous, so
    # we will skip them
    def want_brok(self, brok):
        if self.in_scheduler_mode:
            return brok.type not in ['program_status', 'initial_host_status',
                                     'initial_hostgroup_status', 'initial_service_status',
                                     'initial_servicegroup_status', 'initial_contact_status',
                                     'initial_contactgroup_status', 'initial_timeperiod_status',
                                     'initial_command_status']
        # Ok you are wondering why we don't add initial_broks_done?
        # It's because the LiveSTatus modules need this part to do internal things.
        # But don't worry, the vanilla regenerator will just skip it in all_done_linking :D

        # Not in don't want? so want! :)
        return True


    def manage_brok(self, brok):
        """ Look for a manager function for a brok, and call it """
        manage = getattr(self, 'manage_' + brok.type + '_brok', None)
        # If we can and want it, got for it :)
        if manage and self.want_brok(brok):
            if brok.type not in ('service_next_schedule', 'host_next_schedule', 'service_check_result',
                                 'host_check_result',
                                 'update_service_status', 'update_host_status', 'update_poller_status',
                                 'update_broker_status',
                                 'update_receiver_status',
                                 'update_scheduler_status'):
                logger.debug('REGEN: manage brok %s:%s' % (brok.type, brok.id))
            return manage(brok)



    def update_element(self, e, data):
        for prop in data:
            setattr(e, prop, data[prop])


    # The groups, contacts, commands and timeperiods are found by name and live
    # from one configuration to the next, but the arbiter numbers them again
    # each time: with these ids, a new one could take the place of another one
    # in our containers. So they keep the id they got here.
    def update_shared_element(self, e, data):
        self.update_element(e, {prop: value for prop, value in data.items() if prop != 'id'})
        self.remember_shared_element(e, data)


    def remember_shared_element(self, e, data):
        names = self.inp_shared_names.setdefault(data['instance_id'], set())
        names.add((e.my_type, e.get_name()))


    # Now we get all data about an instance, link all this stuff :)
    def all_done_linking(self, inst_id):

        # In a scheduler we are already "linked" so we can skip this
        if self.in_scheduler_mode:
            logger.debug("Regenerator: We skip the all_done_linking phase because we are in a scheduler")
            return

        start = time.time()
        logger.debug("In ALL Done linking phase for instance %s" % inst_id)
        # check if the instance is really defined, so got ALL the
        # init phase
        if inst_id not in self.configs and inst_id != self.MOVING:
            logger.debug("Warning: the instance %d is not fully given, bailout" % inst_id)
            return

        # Try to load the in progress list and make them available for
        # finding
        try:
            inp_hosts = self.inp_hosts[inst_id]
            inp_hostgroups = self.inp_hostgroups[inst_id]
            inp_contactgroups = self.inp_contactgroups[inst_id]
            inp_services = self.inp_services[inst_id]
            inp_servicegroups = self.inp_servicegroups[inst_id]
        except Exception as exp:
            logger.error("[Regen] Warning all done: %s" % exp)
            return

        gone = self._set_aside_moving_hosts(inst_id, inp_hosts)

        # Other threads read our objects while we link the new ones. So work on
        # a copy of ourselves, with containers of its own: the readers have the
        # previous version, complete, until the new one is.
        new = copy.copy(self)
        kept_hosts, kept_services = new._link_instance(
            inst_id, gone, inp_hosts, inp_hostgroups, inp_contactgroups, inp_services,
            inp_servicegroups)
        new.before_publish()

        # One dict.update() from a dict: no other thread can see only a part of it
        self.__dict__.update({name: getattr(new, name) for name in self.rebuilt})

        # The objects of the other instances go on, in the new groups
        for h in kept_hosts:
            h.hostgroups = self._same_groups(self.hostgroups, h.hostgroups)
        for s in kept_services:
            s.servicegroups = self._same_groups(self.servicegroups, s.servicegroups)

        logger.debug("[Regen] ALL LINKING TIME %s" % (time.time() - start))

        # clean old objects
        del self.inp_hosts[inst_id]
        del self.inp_hostgroups[inst_id]
        del self.inp_contactgroups[inst_id]
        del self.inp_services[inst_id]
        del self.inp_servicegroups[inst_id]


    def _set_aside_moving_hosts(self, inst_id, inp_hosts):
        """
        This instance has new objects: look for the hosts that it does not have any
        more. They were deleted, unless another instance is about to send them.
        Return the instances whose current objects must go.
        """
        now = time.monotonic()
        self.reload_dates[inst_id] = now
        if inst_id == self.MOVING or all(
                now - self.reload_dates.get(other, float('-inf')) < self.RELOAD_TIME
                for other in self.configs if other != inst_id):
            self.moving_until = None
            return (inst_id, self.MOVING)
        for h in self.hosts:
            if h.instance_id == inst_id and not inp_hosts.find_by_name(h.get_name()):
                self.moving_until = now + self.RELOAD_TIME
                for o in [h] + h.services:
                    o.instance_id = self.MOVING
        return (inst_id,)


    def before_publish(self):
        """
        Called on the new version of our objects, linked but not visible yet.
        Derived classes can add here what they need on the containers.
        """
        pass


    def _same_groups(self, groups, old_groups):
        """The current version of some groups"""
        found = [groups.find_by_name(group.get_name()) for group in old_groups]
        return [group for group in found if group]


    def _merge_groups(self, groups, inp_groups, known, kept=None):
        """
        New version of a container of groups: the ones that this instance has
        just sent, plus the ones that only the others know (their names are in
        ``known``, the other groups were deleted). No group is changed
        in place. ``kept`` holds the members that stay, from the other instances.
        """
        merged = groups.__class__([])
        for group in inp_groups:
            old = groups.find_by_name(group.get_name())
            if old and kept is not None:
                group.members = [m for m in old.members if m.id in kept] + group.members
            merged.add_item(group)
        for old in groups:
            if ((old.my_type, old.get_name()) not in known
                    or merged.find_by_name(old.get_name())):
                continue
            group = copy.copy(old)
            if kept is not None:
                group.members = [m for m in old.members if m.id in kept]
            merged.add_item(group)
        return merged


    def _link_instance(self, inst_id, gone, inp_hosts, inp_hostgroups, inp_contactgroups,
                       inp_services, inp_servicegroups):
        """
        Replace our containers by new ones, with the new objects of this
        instance and the current ones of the others, which are returned.
        The current objects of the instances in ``gone`` are dropped.
        """
        # What no instance sends any more was deleted from the configuration
        self.shared_names[inst_id] = self.inp_shared_names.pop(inst_id, set())
        known = set().union(*self.shared_names.values(), *self.inp_shared_names.values())
        for name in ('contacts', 'notificationways', 'commands', 'timeperiods'):
            items = getattr(self, name)
            setattr(self, name, items.__class__(
                [item for item in items if (item.my_type, item.get_name()) in known]))

        # The hosts of the other instances stay, unless they moved to this one
        kept_hosts = [h for h in self.hosts if h.instance_id not in gone
                      and not inp_hosts.find_by_name(h.get_name())]
        self.hosts = Hosts(kept_hosts)
        kept_services = [s for s in self.services if s.instance_id not in gone
                         and (s.host is None or s.host.id in self.hosts)]
        self.services = Services(kept_services)

        # Link HOSTGROUPS with hosts
        for hg in inp_hostgroups:
            new_members = []
            for (i, hname) in hg.members:
                h = inp_hosts.find_by_name(hname)
                if h:
                    new_members.append(h)
            hg.members = new_members

        # Merge HOSTGROUPS with real ones
        self.hostgroups = self._merge_groups(self.hostgroups, inp_hostgroups, known, self.hosts)

        # Now link HOSTS with hostgroups, and commands
        for h in inp_hosts:
            # print "Linking %s groups %s" % (h.get_name(), h.hostgroups)
            new_hostgroups = []
            for hgname in h.hostgroups.split(','):
                hgname = hgname.strip()
                hg = self.hostgroups.find_by_name(hgname)
                if hg:
                    new_hostgroups.append(hg)
            h.hostgroups = new_hostgroups

            # Now link Command() objects
            self.linkify_a_command(h, 'check_command')
            self.linkify_a_command(h, 'event_handler')
            self.linkify_a_command(h, 'maintenance_check_command')

            # Now link timeperiods
            self.linkify_a_timeperiod_by_name(h, 'notification_period')
            self.linkify_a_timeperiod_by_name(h, 'check_period')
            self.linkify_a_timeperiod_by_name(h, 'maintenance_period')
            self.linkify_a_timeperiod_by_name(h, 'maintenance_check_period')

            # And link contacts too
            self.linkify_contacts(h, 'contacts')

            # We can really declare this host OK now
            h.id = next(self.new_ids)
            self.hosts.add_item(h)

        # Count the tags
        self.tags = {}
        for h in self.hosts:
            for t in h.tags:
                self.tags[t] = self.tags.get(t, 0) + 1

        # Link SERVICEGROUPS with services
        for sg in inp_servicegroups:
            new_members = []
            for (i, sname) in sg.members:
                if i not in inp_services:
                    continue
                s = inp_services[i]
                new_members.append(s)
            sg.members = new_members


        # Merge SERVICEGROUPS with real ones
        self.servicegroups = self._merge_groups(self.servicegroups, inp_servicegroups, known,
                                                self.services)

        # Now link SERVICES with hosts, servicesgroups, and commands
        for s in inp_services:
            new_servicegroups = []
            for sgname in s.servicegroups.split(','):
                sgname = sgname.strip()
                sg = self.servicegroups.find_by_name(sgname)
                if sg:
                    new_servicegroups.append(sg)
            s.servicegroups = new_servicegroups

            # Now link with host
            hname = s.host_name
            s.host = self.hosts.find_by_name(hname)
            if s.host:
                s.host.services.append(s)

            # Now link Command() objects
            self.linkify_a_command(s, 'check_command')
            self.linkify_a_command(s, 'event_handler')
            self.linkify_a_command(s, 'maintenance_check_command')

            # Now link timeperiods
            self.linkify_a_timeperiod_by_name(s, 'notification_period')
            self.linkify_a_timeperiod_by_name(s, 'check_period')
            self.linkify_a_timeperiod_by_name(s, 'maintenance_period')
            self.linkify_a_timeperiod_by_name(s, 'maintenance_check_period')

            # And link contacts too
            self.linkify_contacts(s, 'contacts')

            # We can really declare this service OK now
            s.id = next(self.new_ids)
            self.services.add_item(s, index=True)

        # Count the tags
        self.services_tags = {}
        for s in self.services:
            for t in s.tags:
                self.services_tags[t] = self.services_tags.get(t, 0) + 1

        # Add realm of theses hosts. Only the first is useful
        for h in inp_hosts:
            self.realms.add(h.realm)
            break

        # Now we can link all impacts/source problem list
        # but only for the new ones here of course
        for h in inp_hosts:
            self.linkify_dict_srv_and_hosts(h, 'impacts')
            self.linkify_dict_srv_and_hosts(h, 'source_problems')
            self.linkify_host_and_hosts(h, 'parents')
            self.linkify_host_and_hosts(h, 'childs')
            self.linkify_dict_srv_and_hosts(h, 'parent_dependencies')
            self.linkify_dict_srv_and_hosts(h, 'child_dependencies')


        # Now services too
        for s in inp_services:
            self.linkify_dict_srv_and_hosts(s, 'impacts')
            self.linkify_dict_srv_and_hosts(s, 'source_problems')
            self.linkify_dict_srv_and_hosts(s, 'parent_dependencies')
            self.linkify_dict_srv_and_hosts(s, 'child_dependencies')

        # Linking TIMEPERIOD exclude with real ones now
        for tp in self.timeperiods:
            new_exclude = []
            for ex in tp.exclude:
                exname = ex.timeperiod_name
                t = self.timeperiods.find_by_name(exname)
                if t:
                    new_exclude.append(t)
            tp.exclude = new_exclude

        # Link CONTACTGROUPS with contacts
        for cg in inp_contactgroups:
            new_members = []
            for (i, cname) in cg.members:
                c = self.contacts.find_by_name(cname)
                if c:
                    new_members.append(c)
            cg.members = new_members

        # The contacts are the same for all the instances: the last list is the good one
        self.contactgroups = self._merge_groups(self.contactgroups, inp_contactgroups, known)

        return kept_hosts, kept_services


    # We look for o.prop (CommandCall) and we link the inner
    # Command() object with our real ones
    def linkify_a_command(self, o, prop):
        cc = getattr(o, prop, None)
        # if the command call is void, bypass it
        if not cc:
            setattr(o, prop, None)
            return
        cmdname = cc.command
        c = self.commands.find_by_name(cmdname)
        cc.command = c

    # We look at o.prop and for each command we relink it
    def linkify_commands(self, o, prop):
        v = getattr(o, prop, None)
        if not v:
            # If do not have a command list, put a void list instead
            setattr(o, prop, [])
            return

        for cc in v:
            cmdname = cc.command
            c = self.commands.find_by_name(cmdname)
            cc.command = c

    # We look at the timeperiod() object of o.prop
    # and we replace it with our true one
    def linkify_a_timeperiod(self, o, prop):
        t = getattr(o, prop, None)
        if not t:
            setattr(o, prop, None)
            return
        tpname = t.timeperiod_name
        tp = self.timeperiods.find_by_name(tpname)
        setattr(o, prop, tp)

    # same than before, but the value is a string here
    def linkify_a_timeperiod_by_name(self, o, prop):
        tpname = getattr(o, prop, None)
        if not tpname:
            setattr(o, prop, None)
            return
        tp = self.timeperiods.find_by_name(tpname)
        setattr(o, prop, tp)

    def linkify_a_notificationway(self, nw):
        for prop in ('host_notification_commands', 'service_notification_commands'):
            self.linkify_commands(nw, prop)
        for prop in ('host_notification_period', 'service_notification_period'):
            self.linkify_a_timeperiod(nw, prop)

    # We look at o.prop and for each contacts in it,
    # we replace it with true object in self.contacts
    def linkify_contacts(self, o, prop):
        v = getattr(o, prop)

        if not v:
            return

        new_v = []
        for cname in v:
            c = self.contacts.find_by_name(cname)
            if c:
                new_v.append(c)
        setattr(o, prop, new_v)

    # We got a service/host dict, we want to get back to a
    # flat list
    def find_srv_and_hosts(self, names):
        if not names:
            return []
        found = []
        for name in names['services']:
            # The description can hold a '/' too, like "Disk /var"
            hname, sdesc = name.split('/', 1)
            found.append(self.services.find_srv_by_name_and_hostname(hname, sdesc))
        for hname in names['hosts']:
            found.append(self.hosts.find_by_name(hname))
        return [o for o in found if o]


    def linkify_dict_srv_and_hosts(self, o, prop):
        setattr(o, prop, self.find_srv_and_hosts(getattr(o, prop)))


    def find_hosts(self, names):
        found = [self.hosts.find_by_name(hname) for hname in names or []]
        return [h for h in found if h]


    def linkify_host_and_hosts(self, o, prop):
        setattr(o, prop, self.find_hosts(getattr(o, prop)))

###############
# Brok management part
###############

    def before_after_hook(self, brok, obj):
        """
        This can be used by derived classes to compare the data in the brok
        with the object which will be updated by these data. For example,
        it is possible to find out in this method whether the state of a
        host or service has changed.
        """
        pass

#######
# INITIAL PART
#######

    # A scheduler sends it before its initial broks: we already replace all its
    # objects after them. But the broker sends it, with 'removed', for a scheduler
    # that it does not follow any more
    def manage_clean_all_my_instance_id_brok(self, b):
        inst_id = b.data['instance_id']
        if not b.data.get('removed') or inst_id not in self.configs:
            return
        logger.debug("[Regen] Forget the instance %s", inst_id)
        self.forget_objects(inst_id)
        del self.configs[inst_id]


    # As if this instance had no object
    def forget_objects(self, inst_id):
        self.reset_in_progress(inst_id)
        self.all_done_linking(inst_id)
        self.reload_dates.pop(inst_id, None)


    def reset_in_progress(self, inst_id):
        self.inp_hosts[inst_id] = Hosts([])
        self.inp_services[inst_id] = Services([])
        self.inp_hostgroups[inst_id] = Hostgroups([])
        self.inp_servicegroups[inst_id] = Servicegroups([])
        self.inp_contactgroups[inst_id] = Contactgroups([])
        self.inp_shared_names[inst_id] = set()


    def manage_program_status_brok(self, b):
        data = b.data
        c_id = data['instance_id']
        logger.debug("[Regen] Creating config: %s" % c_id)

        # We get a real Conf object ,adn put our data
        c = Config()
        self.update_element(c, data)

        # Clean all in_progress things.
        self.reset_in_progress(c_id)

        # And we save it
        self.configs[c_id] = c

        # The previous objects of this instance stay until all_done_linking():
        # the new ones are not there yet.


    # Get a new host. Add in in in progress tab
    def manage_initial_host_status_brok(self, b):
        data = b.data
        hname = data['host_name']
        inst_id = data['instance_id']

        # Try to get the inp progress Hosts
        try:
            inp_hosts = self.inp_hosts[inst_id]
        except Exception as exp:  # not good. we will cry in theprogram update
            logger.error("[Regen] host_check_result:: Not good!  %s" % exp)
            return
        # logger.debug("Creating a host: %s in instance %d" % (hname, inst_id))

        h = Host({})
        self.update_element(h, data)

        # We need to rebuild Downtime and Comment relationship
        for dtc in h.downtimes + h.comments:
            dtc.ref = h

        # Ok, put in in the in progress hosts
        inp_hosts[h.id] = h


    # From now we only create a hostgroup in the in prepare
    # part. We will link at the end.
    def manage_initial_hostgroup_status_brok(self, b):
        data = b.data
        hgname = data['hostgroup_name']
        inst_id = data['instance_id']

        # Try to get the inp progress Hostgroups
        try:
            inp_hostgroups = self.inp_hostgroups[inst_id]
        except Exception as exp:  # not good. we will cry in theprogram update
            logger.error("[regen] host_check_result:: Not good!   %s" % exp)
            return

        logger.debug("Creating a hostgroup: %s in instance %d" % (hgname, inst_id))

        # With void members
        hg = Hostgroup([])

        # populate data
        self.update_shared_element(hg, data)

        # We will link hosts into hostgroups later
        # so now only save it
        inp_hostgroups[hg.id] = hg


    def manage_initial_service_status_brok(self, b):
        data = b.data
        hname = data['host_name']
        sdesc = data['service_description']
        inst_id = data['instance_id']

        # Try to get the inp progress Hosts
        try:
            inp_services = self.inp_services[inst_id]
        except Exception as exp:  # not good. we will cry in theprogram update
            logger.error("[Regen] host_check_result  Not good!  %s" % exp)
            return
        # logger.debug("Creating a service: %s/%s in instance %d" % (hname, sdesc, inst_id))

        s = Service({})
        self.update_element(s, data)

        # We need to rebuild Downtime and Comment relationship
        for dtc in s.downtimes + s.comments:
            dtc.ref = s

        # Ok, put in in the in progress hosts
        inp_services[s.id] = s


    # We create a servicegroup in our in progress part
    # we will link it after
    def manage_initial_servicegroup_status_brok(self, b):
        data = b.data
        sgname = data['servicegroup_name']
        inst_id = data['instance_id']

        # Try to get the inp progress Hostgroups
        try:
            inp_servicegroups = self.inp_servicegroups[inst_id]
        except Exception as exp:  # not good. we will cry in theprogram update
            logger.error("[Regen] manage_initial_servicegroup_status_brok:: Not good!  %s" % exp)
            return

        logger.debug("Creating a servicegroup: %s in instance %d" % (sgname, inst_id))

        # With void members
        sg = Servicegroup([])

        # populate data
        self.update_shared_element(sg, data)

        # We will link hosts into hostgroups later
        # so now only save it
        inp_servicegroups[sg.id] = sg


    # For Contacts, it's a global value, so 2 cases:
    # We got it -> we update it
    # We don't -> we create it
    # In both cases we need to relink it
    def manage_initial_contact_status_brok(self, b):
        data = b.data
        cname = data['contact_name']

        for prop in self.skipped_contact_props:
            del data[prop]

        # Now manage notification ways too
        # Same than for contacts. We create or
        # update. The contact only gets linked ones: other threads read it. It keeps its own
        # ones: an external command can change their periods for this contact only
        for cnw in data['notificationways']:
            self.linkify_a_notificationway(cnw)
            nwname = cnw.notificationway_name
            nw = self.notificationways.find_by_name(nwname)
            if not nw:
                logger.debug("Creating notif way %s" % nwname)
                nw = NotificationWay([])
                nw.notificationway_name = nwname
                self.notificationways.add_item(nw)
            # Now update it
            for prop in NotificationWay.properties:
                if hasattr(cnw, prop):
                    setattr(nw, prop, getattr(cnw, prop))
            self.remember_shared_element(nw, data)

        c = self.contacts.find_by_name(cname)
        if c:
            self.update_shared_element(c, data)
        else:
            c = Contact({})
            self.update_shared_element(c, data)
            self.contacts.add_item(c)


    # From now we only create a hostgroup with unlink data in the
    # in prepare list. We will link all of them at the end.
    def manage_initial_contactgroup_status_brok(self, b):
        data = b.data
        cgname = data['contactgroup_name']
        inst_id = data['instance_id']

        # Try to get the inp progress Contactgroups
        try:
            inp_contactgroups = self.inp_contactgroups[inst_id]
        except Exception as exp:  # not good. we will cry in theprogram update
            logger.error("[Regen] manage_initial_contactgroup_status_brok Not good!  %s" % exp)
            return

        logger.debug("Creating an contactgroup: %s in instance %d" % (cgname, inst_id))

        # With void members
        cg = Contactgroup([])

        # populate data
        self.update_shared_element(cg, data)

        # We will link contacts into contactgroups later
        # so now only save it
        inp_contactgroups[cg.id] = cg


    # For Timeperiods we got 2 cases: do we already got the command or not.
    # if got: just update it
    # if not: create it and declare it in our main commands
    def manage_initial_timeperiod_status_brok(self, b):
        data = b.data
        # print "Creating timeperiod", data
        tpname = data['timeperiod_name']

        tp = self.timeperiods.find_by_name(tpname)
        if tp:
            # print "Already existing timeperiod", tpname
            self.update_shared_element(tp, data)
        else:
            # print "Creating Timeperiod:", tpname
            tp = Timeperiod({})
            self.update_shared_element(tp, data)
            self.timeperiods.add_item(tp)


    # For command we got 2 cases: do we already got the command or not.
    # if got: just update it
    # if not: create it and declare it in our main commands
    def manage_initial_command_status_brok(self, b):
        data = b.data
        cname = data['command_name']

        c = self.commands.find_by_name(cname)
        if c:
            # print "Already existing command", cname, "updating it"
            self.update_shared_element(c, data)
        else:
            # print "Creating a new command", cname
            c = Command({})
            self.update_shared_element(c, data)
            self.commands.add_item(c)


    def manage_initial_scheduler_status_brok(self, b):
        data = b.data
        scheduler_name = data['scheduler_name']
        sched = SchedulerLink({})
        self.update_element(sched, data)
        self.schedulers[scheduler_name] = sched



    def manage_initial_poller_status_brok(self, b):
        data = b.data
        poller_name = data['poller_name']
        poller = PollerLink({})
        self.update_element(poller, data)
        self.pollers[poller_name] = poller


    def manage_initial_reactionner_status_brok(self, b):
        data = b.data
        reactionner_name = data['reactionner_name']
        reac = ReactionnerLink({})
        self.update_element(reac, data)
        self.reactionners[reactionner_name] = reac



    def manage_initial_broker_status_brok(self, b):
        data = b.data
        broker_name = data['broker_name']

        broker = BrokerLink({})

        self.update_element(broker, data)

        # print "CMD:", c
        self.brokers[broker_name] = broker



    def manage_initial_receiver_status_brok(self, b):
        data = b.data
        receiver_name = data['receiver_name']
        receiver = ReceiverLink({})
        self.update_element(receiver, data)
        self.receivers[receiver_name] = receiver




    # The arbiter gives the names of all the daemons, then their status: forget the ones that
    # are no longer in the configuration
    def manage_daemon_names_brok(self, b):
        for table in ('schedulers', 'pollers', 'reactionners', 'brokers', 'receivers'):
            links = getattr(self, table)
            for name in set(links.items).difference(b.data[table]):
                del links[name]


    # This brok is here when the WHOLE initial phase is done.
    # So we got all data, we can link all together :)
    def manage_initial_broks_done_brok(self, b):
        inst_id = b.data['instance_id']
        self.all_done_linking(inst_id)


#################
# Status Update part
#################

# A scheduler send us a "I'm alive" brok. If we never
# heard about this one, we got some problem and we
# ask him some initial data :)
    def manage_update_program_status_brok(self, b):
        data = b.data
        c_id = data['instance_id']

        if self.moving_until is not None and time.monotonic() > self.moving_until:
            self.forget_objects(self.MOVING)

        # If we got an update about an unknown instance, cry and ask for a full
        # version!
        if c_id not in self.configs.keys():
            # Do not ask data too quickly, very dangerous: one a minute for each
            # instance. But the first time at once: our module was restarted, the
            # clients see nothing
            now = time.monotonic()
            last = self.asked_data.get(c_id)
            if self.from_q is not None and (last is None or now - last > 60):
                logger.debug("I ask the broker for instance id data: %s" % c_id)
                msg = Message(id=0, type='NeedData', data={'full_instance_id': c_id})
                self.from_q.put(msg)
                self.asked_data[c_id] = now
            return

        # Ok, good conf, we can update it
        c = self.configs[c_id]
        self.update_element(c, data)


    # The host or the service that a brok updates, but only if this instance still
    # has it: when it goes to another scheduler, the previous one can send a last
    # result. This one must not take the object back, nor give it an old state.
    def find_updated(self, data):
        if 'service_description' in data:
            o = self.services.find_srv_by_name_and_hostname(data['host_name'],
                                                            data['service_description'])
        else:
            o = self.hosts.find_by_name(data['host_name'])
        if o and data.get('instance_id', o.instance_id) == o.instance_id:
            return o
        return None


    # The external commands CHANGE_* can give another command, or another period, to a host or
    # to a service. The brok has their names. With an unknown one we keep what we have
    def link_commands_and_periods(self, data):
        for prop in ('check_command', 'event_handler', 'maintenance_check_command'):
            call = data[prop] = data[prop] or None
            if call:
                call.command = self.commands.find_by_name(call.command)
                if call.command is None:
                    del data[prop]
        for prop in ('check_period', 'notification_period', 'maintenance_period',
                     'maintenance_check_period'):
            name = data[prop]
            data[prop] = self.timeperiods.find_by_name(name) if name else None
            if name and data[prop] is None:
                del data[prop]


    # In fact, an update of a host is like a check return
    def manage_update_host_status_brok(self, b):
        # There are some properties that should not change and are already linked
        # so just remove them
        clean_prop = ['id', 'hostgroups', 'contacts', 'contact_groups', 'realm', 'escalations']

        # some are only use when a topology change happened
        toplogy_change = b.data['topology_change']
        if not toplogy_change:
            other_to_clean = ['childs', 'parents', 'child_dependencies', 'parent_dependencies']
            clean_prop.extend(other_to_clean)

        data = b.data
        for prop in clean_prop:
            del data[prop]

        h = self.find_updated(data)

        if h:
            self.before_after_hook(b, h)

            # Link the data before the host gets them: other threads read it.
            # We can have some change in our impacts and source problems.
            to_link = ['impacts', 'source_problems']

            # If the topology change, update it
            if toplogy_change:
                logger.debug("Topology change for %s %s"  % (h.get_name(), h.parent_dependencies))
                data['parents'] = self.find_hosts(data['parents'])
                data['childs'] = self.find_hosts(data['childs'])
                to_link.extend(['parent_dependencies', 'child_dependencies'])
            for prop in to_link:
                data[prop] = self.find_srv_and_hosts(data[prop])
            self.link_commands_and_periods(data)

            # Relink downtimes and comments
            for dtc in data['downtimes'] + data['comments']:
                dtc.ref = h

            self.update_element(h, data)


    # In fact, an update of a service is like a check return
    def manage_update_service_status_brok(self, b):
        # There are some properties that should not change and are already linked
        # so just remove them
        clean_prop = ['id', 'servicegroups', 'contacts', 'contact_groups', 'escalations']

        # some are only use when a topology change happened
        toplogy_change = b.data['topology_change']
        if not toplogy_change:
            other_to_clean = ['child_dependencies', 'parent_dependencies']
            clean_prop.extend(other_to_clean)

        data = b.data
        for prop in clean_prop:
            del data[prop]

        s = self.find_updated(data)
        if s:
            self.before_after_hook(b, s)

            # Link the data before the service gets them: other threads read it.
            # We can have some change in our impacts and source problems.
            to_link = ['impacts', 'source_problems']

            # If the topology change, update it
            if toplogy_change:
                to_link.extend(['parent_dependencies', 'child_dependencies'])
            for prop in to_link:
                data[prop] = self.find_srv_and_hosts(data[prop])
            self.link_commands_and_periods(data)

            # Relink downtimes and comments with the service
            for dtc in data['downtimes'] + data['comments']:
                dtc.ref = s

            self.update_element(s, data)


    # The external commands can change its notifications, its periods or its variables
    def manage_update_contact_status_brok(self, b):
        data = b.data
        c = self.contacts.find_by_name(data['contact_name'])
        if c:
            for prop in ('id',) + self.skipped_contact_props:
                del data[prop]
            for nw in data['notificationways']:
                self.linkify_a_notificationway(nw)
            self.update_element(c, data)


    def manage_update_broker_status_brok(self, b):
        data = b.data
        broker_name = data['broker_name']
        try:
            s = self.brokers[broker_name]
            self.update_element(s, data)
        except Exception:
            pass


    def manage_update_receiver_status_brok(self, b):
        data = b.data
        receiver_name = data['receiver_name']
        try:
            s = self.receivers[receiver_name]
            self.update_element(s, data)
        except Exception:
            pass


    def manage_update_reactionner_status_brok(self, b):
        data = b.data
        reactionner_name = data['reactionner_name']
        try:
            s = self.reactionners[reactionner_name]
            self.update_element(s, data)
        except Exception:
            pass


    def manage_update_poller_status_brok(self, b):
        data = b.data
        poller_name = data['poller_name']
        try:
            s = self.pollers[poller_name]
            self.update_element(s, data)
        except Exception:
            pass


    def manage_update_scheduler_status_brok(self, b):
        data = b.data
        scheduler_name = data['scheduler_name']
        try:
            s = self.schedulers[scheduler_name]
            self.update_element(s, data)
            # print "S:", s
        except Exception:
            pass


#################
# Check result and schedule part
#################
    def manage_host_check_result_brok(self, b):
        data = b.data
        h = self.find_updated(data)
        if h:
            self.before_after_hook(b, h)
            self.update_element(h, data)


    # this brok should arrive within a second after the host_check_result_brok
    def manage_host_next_schedule_brok(self, b):
        self.manage_host_check_result_brok(b)


    # A service check have just arrived, we UPDATE data info with this
    def manage_service_check_result_brok(self, b):
        data = b.data
        s = self.find_updated(data)
        if s:
            self.before_after_hook(b, s)
            self.update_element(s, data)


    # A service check update have just arrived, we UPDATE data info with this
    def manage_service_next_schedule_brok(self, b):
        self.manage_service_check_result_brok(b)
