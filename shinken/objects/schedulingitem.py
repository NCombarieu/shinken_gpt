#!/usr/bin/python

# -*- coding: utf-8 -*-

# Copyright (C) 2009-2014:
#    Gabes Jean, naparuba@gmail.com
#    Gerhard Lausser, Gerhard.Lausser@consol.de
#    Gregory Starck, g.starck@gmail.com
#    Hartmut Goebel, h.goebel@goebel-consult.de
#    Thibault Cohen, thibault.cohen@savoirfairelinux.com
#    Francois Mikus, fmikus@acktomic.com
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

""" This class is a common one for service/host. Here you
will find all scheduling related functions, like the schedule
or the consume_check. It's a very important class!
"""

from __future__ import absolute_import, division, print_function, unicode_literals

import re
import random
import time
import traceback

from shinken.objects.item import Item
from shinken.check import Check
from shinken.notification import Notification
from shinken.macroresolver import MacroResolver
from shinken.eventhandler import EventHandler
from shinken.dependencynode import DependencyNodeFactory
from shinken.log import logger
from shinken.misc.common import DICT_MODATTR
from shinken.util import format_date

# on system time change just reevaluate the following attributes:
on_time_change_update = (
    'last_notification',
    'last_state_change',
    'last_hard_state_change',
    'last_maintenance_state_change',
    'maintenance_confirmed_at',
)

# In minutes (interval_length), for a problem that no contact got yet
NOTIFICATION_RETRY = 5
NOTIFICATION_WAIT_RESULT = 30


class SchedulingItem(Item):

    # global counters used for [current|last]_[host|service]_[event|problem]_id
    current_event_id = 0
    current_problem_id = 0
    check_variants = ("state", "maintenance")
    default_check_variant = "state"
    maintenance_downtime = None

    # Call by serialize to data-ify the host
    # we do a dict because list are too dangerous for
    # retention save and co :( even if it's more
    # extensive
    # The setstate function do the inverse
    def __getstate__(self):
        cls = self.__class__
        # id is not in *_properties
        res = {'id': self.id}
        for prop in cls.properties:
            if hasattr(self, prop):
                res[prop] = getattr(self, prop)
        for prop in cls.running_properties:
            if hasattr(self, prop):
                res[prop] = getattr(self, prop)
        return res

    # Inversed function of __getstate__
    def __setstate__(self, state):
        cls = self.__class__
        self.id = state['id']
        for prop in cls.properties:
            if prop in state:
                setattr(self, prop, state[prop])
        for prop in cls.running_properties:
            if prop in state:
                setattr(self, prop, state[prop])

    def set_initial_state(self, mapping):
        """
        Sets the object's initial state, state_id, and output attributes if
        initial other than default values are wanted.

        The allowed states have to be given in the mapping dictionnary,
        following the pattern below:

            {
                "o": {
                    "state": "OK",
                    "state_id": 0
                },
                ...
            }

        :param mapping: The mapping describing the allowed states
        """
        # Enforced initial state
        init_state = getattr(self, "initial_state", "")
        if init_state:
            if init_state in mapping:
                self.state = mapping[init_state]["state"]
                self.state_id = mapping[init_state]["state_id"]
            else:
                err = "invalid initial_state: %s, should be one of %s" % (
                    init_state, ", ".join(sorted(mapping.keys())))
                self.configuration_errors.append(err)

        # Enforced check output
        output = getattr(self, "initial_output", "")
        if output:
            self.output = self.long_output = output

    # Register the son in my child_dependencies, and
    # myself in its parent_dependencies
    def register_son_in_parent_child_dependencies(self, son):
        # So we register it in our list
        self.child_dependencies.add(son)

        # and us to its parents
        son.parent_dependencies.add(self)

    # Add a flapping change, but no more than 20 states
    # Then update the self.is_flapping bool by calling update_flapping
    def add_flapping_change(self, b):
        cls = self.__class__

        # If this element is not in flapping check, or
        # the flapping is globally disable, bailout
        if not self.flap_detection_enabled or not cls.enable_flap_detection:
            return

        self.flapping_changes.append(b)

        # Keep just 20 changes (global flap_history value)
        flap_history = cls.flap_history

        if len(self.flapping_changes) > flap_history:
            self.flapping_changes.pop(0)

        # Now we add a value, we update the is_flapping prop
        self.update_flapping()

    # We update the is_flapping prop with value in self.flapping_states
    # Old values have less weight than new ones
    def update_flapping(self):
        flap_history = self.__class__.flap_history
        # We compute the flapping change in %
        r = 0.0
        i = 0
        for b in self.flapping_changes:
            i += 1
            if b:
                r += i * (1.2 - 0.8) / flap_history + 0.8
        r = r / flap_history
        r *= 100

        # We can update our value
        self.percent_state_change = r

        # Look if we are full in our states, because if not
        # the value is not accurate
        is_full = len(self.flapping_changes) >= flap_history

        # Now we get the low_flap_threshold and high_flap_threshold values
        # They can be from self, or class
        (low_flap_threshold, high_flap_threshold) = (self.low_flap_threshold,
                                                     self.high_flap_threshold)
        if low_flap_threshold == -1:
            cls = self.__class__
            low_flap_threshold = cls.global_low_flap_threshold
        if high_flap_threshold == -1:
            cls = self.__class__
            high_flap_threshold = cls.global_high_flap_threshold

        # Now we check is flapping change, but only if we got enough
        # states to look at the value accuracy
        if self.is_flapping and r < low_flap_threshold and is_full:
            self.is_flapping = False
            # We also raise a log entry
            self.raise_flapping_stop_log_entry(r, low_flap_threshold)
            # and a notification
            self.remove_flapping_notifications()
            self.create_notifications('FLAPPINGSTOP')
            # And update our status for modules
            b = self.get_update_status_brok()
            self.broks.append(b)

        if not self.is_flapping and r >= high_flap_threshold and is_full:
            self.is_flapping = True
            # We also raise a log entry
            self.raise_flapping_start_log_entry(r, high_flap_threshold)
            # and a notification
            self.remove_flapping_notifications()
            self.create_notifications('FLAPPINGSTART')
            # And update our status for modules
            b = self.get_update_status_brok()
            self.broks.append(b)

    # Add an attempt but cannot be more than max_check_attempts
    def add_attempt(self):
        self.attempt += 1
        self.attempt = min(self.attempt, self.max_check_attempts)

    # Return True if attempt is at max
    def is_max_attempts(self):
        return self.attempt >= self.max_check_attempts

    # Call by scheduler to see if last state is older than
    # freshness_threshold if check_freshness, then raise a check
    # even if active check is disabled
    def do_check_freshness(self):
        now = time.time()
        # Before, check if class (host or service) have check_freshness OK
        # Then check if item want freshness, then check freshness
        cls = self.__class__
        if not self.is_in_checking():
            if cls.global_check_freshness:
                if self.check_freshness and self.freshness_threshold != 0:
                    threshold = self.freshness_threshold + cls.additional_freshness_latency
                    if self.last_state_update < now - threshold:
                        # Fred: Do not raise a check for passive
                        # only checked hosts when not in check period ...
                        if self.passive_checks_enabled and not self.active_checks_enabled:
                            if self.check_period is None or self.check_period.is_time_valid(now):
                                # Raise a log. No age if there was never a result
                                stale_by = None
                                if self.has_been_checked:
                                    stale_by = int(now - self.last_state_update - threshold)
                                self.raise_freshness_log_entry(stale_by, int(threshold))
                                # And a new check
                                return self.launch_check(now)
                            else:
                                logger.debug(
                                    "Should have checked freshness for passive only"
                                    " checked host:%s, but host is not in check period.",
                                    self.host_name
                                )
        return None

    def set_myself_as_problem(self, send_brok=True):
        """
        Raise all impact from my error. I'm setting myself as a problem, and
        I register myself as this in all hosts/services that depend_on_me.
        So they are now my impacts.

        This method may be called to correctly reinitialize the object state
        after the retention data has been loaded. In such a situation, a
        brok shold not be emitted if the state is modified. The send_brok
        variable reflects this.

        :param bool send_brok: Should a brok be emitted if the object state
                               is modified.
        """
        now = time.time()
        updated = False

        if self.is_problem is False:
            self.is_problem = True
            updated = True

        # we should warn potentials impact of our problem
        # and they should be cool to register them so I've got
        # my impacts list
        impacts = list(self.impacts)
        for (impact, status, dep_type, tp, inh_par) in self.act_depend_of_me:
            # Check if the status is ok for impact
            for s in status:
                if self.is_state(s):
                    # now check if we should bailout because of a
                    # not good timeperiod for dep
                    if tp is None or tp.is_time_valid(now):
                        new_impacts = impact.register_a_problem(self, send_brok)
                        impacts.extend(new_impacts)

        # Only update impacts and create new brok if impacts changed.
        s_impacts = set(impacts)
        if s_impacts != set(self.impacts):
            self.impacts = list(s_impacts)

            # We can update our business_impact value now
            self.update_business_impact_value()
            updated = True

        if send_brok is True and updated is True:
            # And we register a new broks for update status
            b = self.get_update_status_brok()
            self.broks.append(b)

    # We update our 'business_impact' value with the max of
    # the impacts business_impact if we got impacts. And save our 'configuration'
    # business_impact if we do not have do it before
    # If we do not have impacts, we revert our value
    def update_business_impact_value(self):
        # First save our business_impact if not already do
        if self.my_own_business_impact == -1:
            self.my_own_business_impact = self.business_impact

        # We look at our crit modulations. If one apply, we take apply it
        # and it's done
        in_modulation = False
        for cm in self.business_impact_modulations:
            now = time.time()
            period = cm.modulation_period
            if period is None or period.is_time_valid(now):
                # print("My self", self.get_name(), "go from crit",)
                # self.business_impact, "to crit", cm.business_impact
                self.business_impact = cm.business_impact
                in_modulation = True
                # We apply the first available, that's all
                break

        # If we truly have impacts, we get the max business_impact
        # if it's huge than ourselves
        if len(self.impacts) != 0:
            self.business_impact = max(
                self.business_impact, max([e.business_impact for e in self.impacts])
            )
            return

        # If we are not a problem, we setup our own_crit if we are not in a
        # modulation period
        if self.my_own_business_impact != -1 and not in_modulation:
            self.business_impact = self.my_own_business_impact

    def no_more_a_problem(self, send_brok=True):
        """
        Look for my impacts, and remove me from theirs problems list

        This method may be called to correctly reinitialize the object state
        after the retention data has been loaded. In such a situation, a
        brok shold not be emitted if the state is modified. The send_brok
        variable reflects this.

        :param bool send_brok: Should a brok be emitted if the object state
                               is modified.
        """
        was_pb = self.is_problem
        if self.is_problem:
            self.is_problem = False

            # we warn impacts that we are no more a problem
            for impact in self.impacts:
                impact.deregister_a_problem(self, send_brok)

            # we can just drop our impacts list
            self.impacts = []

        # We update our business_impact value, it's not a huge thing :)
        self.update_business_impact_value()

        # If we were a problem, we say to everyone
        # our new status, with good business_impact value
        if send_brok is True and was_pb:
            # And we register a new broks for update status
            b = self.get_update_status_brok()
            self.broks.append(b)

    def register_a_problem(self, pb, send_brok=True):
        """
        Call recursively by potentials impacts so they update their
        source_problems list. But do not go below if the problem is not a
        real one for me like If I've got multiple parents for examples.

        This method may be called to correctly reinitialize the object state
        after the retention data has been loaded. In such a situation, a
        brok shold not be emitted if the state is modified. The send_brok
        variable reflects this.

        :param Item pb: The source problem
        :param bool send_brok: Should a brok be emitted if the object state
                               is modified.
        """
        # Maybe we already have this problem? If so, bailout too
        if pb in self.source_problems:
            return []

        now = time.time()
        was_an_impact = self.is_impact
        # Our father already look of he impacts us. So if we are here,
        # it's that we really are impacted
        self.is_impact = True

        impacts = []
        # Ok, if we are impacted, we can add it in our
        # problem list

        # Maybe I was a problem myself, now I can say: not my fault!
        if self.is_problem:
            self.no_more_a_problem()

        # Ok, we are now an impact, we should take the good state
        # but only when we just go in impact state
        if not was_an_impact:
            self.set_impact_state()

        # Ok now we can be a simple impact
        impacts.append(self)
        if pb not in self.source_problems:
            self.source_problems.append(pb)
        # we should send this problem to all potential impact that
        # depend on us
        for (impact, status, dep_type, tp, inh_par) in self.act_depend_of_me:
            # Check if the status is ok for impact
            for s in status:
                if self.is_state(s):
                    # now check if we should bailout because of a
                    # not good timeperiod for dep
                    if tp is None or tp.is_time_valid(now):
                        new_impacts = impact.register_a_problem(pb)
                        impacts.extend(new_impacts)

        if send_brok is True:
            # And we register a new broks for update status
            b = self.get_update_status_brok()
            self.broks.append(b)

        # now we return all impacts (can be void of course)
        return impacts

    def deregister_a_problem(self, pb, send_brok=True):
        """
        Just remove the problem from our problems list
        and check if we are still 'impacted'. It's not recursif because problem
        got the list of all its impacts

        This method may be called to correctly reinitialize the object state
        after the retention data has been loaded. In such a situation, a
        brok shold not be emitted if the state is modified. The send_brok
        variable reflects this.

        :param bool send_brok: Should a brok be emitted if the object state
                               is modified.
        """
        self.source_problems.remove(pb)

        # For know if we are still an impact, maybe our dependencies
        # are not aware of the remove of the impact state because it's not ordered
        # so we can just look at if we still have some problem in our list
        if len(self.source_problems) == 0:
            self.is_impact = False
            # No more an impact, we can unset the impact state
            self.unset_impact_state()

        # And we register a new broks for update status
        b = self.get_update_status_brok()
        self.broks.append(b)

    # When all dep are resolved, this function say if
    # action can be raise or not by viewing dep status
    # network_dep have to be all raise to be no action
    # logic_dep: just one is enough
    # It is asked for each result, and each time that a problem may be notified: the
    # dependency only delays the notification.
    def is_no_action_dependent(self):
        now = time.time()
        parent_is_down = []
        # So if one logic is Raise, is dep
        # is one network is no ok, is not dep
        # at the end, raise no dep
        for (dep, status, type, tp, inh_par) in self.act_depend_of:
            # For logic_dep, only one state raise put no action
            if type == 'logic_dep':
                if tp is not None and not tp.is_time_valid(now):
                    continue
                for s in status:
                    if dep.is_state(s):
                        return True
            # more complicated: if none of the states are match, the host is down
            # so -> network_dep
            else:
                p_is_down = False
                dep_match = [dep.is_state(s) for s in status]
                # check if the parent match a case, so he is down
                if True in dep_match:
                    p_is_down = True
                parent_is_down.append(p_is_down)
        # if a parent is not down (or without parent), no dep can explain the pb
        if not parent_is_down or False in parent_is_down:
            return False
        else:  # every parents are dead, so... It's not my fault, unless I want to know about it anyway :)
            if hasattr(self, 'notification_options'):
                if 'u' in self.notification_options:
                    return False
                else:
                    return True
            else:
                return True

    # We check if we are no action just because of ours parents (or host for
    # service)
    # TODO: factorize with previous check?
    def check_and_set_unreachability(self):
        parent_is_down = []
        # We must have all parents raised to be unreachable
        for (dep, status, type, tp, inh_par) in self.act_depend_of:
            # For logic_dep, only one state raise put no action
            if type == 'network_dep':
                p_is_down = False
                dep_match = [dep.is_state(s) for s in status]
                if True in dep_match:  # the parent match a case, so he is down
                    p_is_down = True
                parent_is_down.append(p_is_down)

        # if a parent is not down, no dep can explain the pb
        # or if we don't have any parents
        if len(parent_is_down) == 0 or False in parent_is_down:
            return
        else:  # every parents are dead, so... It's not my fault :)
            self.set_unreachable()
            return

    # Use to know if I raise dependency for someone else (with status)
    # If I do not raise dep, maybe my dep raise me. If so, I raise dep.
    # So it's a recursive function
    def do_i_raise_dependency(self, status, inherit_parents):
        # Do I raise dep?
        for s in status:
            if self.is_state(s):
                return True

        # If we do not inherit parent, we have no reason to be blocking
        if not inherit_parents:
            return False

        # Ok, I do not raise dep, but my dep maybe raise me
        now = time.time()
        for (dep, status, type, tp, inh_parent) in self.chk_depend_of:
            if dep.do_i_raise_dependency(status, inh_parent):
                if tp is None or tp.is_time_valid(now):
                    return True

        # No, I really do not raise...
        return False

    # Use to know if my dep force me not to be checked
    # So check the chk_depend_of if they raise me
    def is_no_check_dependent(self):
        now = time.time()
        for (dep, status, type, tp, inh_parent) in self.chk_depend_of:
            if tp is None or tp.is_time_valid(now):
                if dep.do_i_raise_dependency(status, inh_parent):
                    return True
        return False

    # call by a bad consume check where item see that he have dep
    # and maybe he is not in real fault.
    def raise_dependencies_check(self, ref_check):
        now = time.time()
        cls = self.__class__
        checks = []
        for (dep, status, type, tp, inh_par) in self.act_depend_of:
            # If the dep timeperiod is not valid, do notraise the dep,
            # None=everytime
            if tp is None or tp.is_time_valid(now):
                # if the update is 'fresh', do not raise dep,
                # cached_check_horizon = cached_service_check_horizon for service
                if dep.last_state_update < now - cls.cached_check_horizon:
                    # Fred : passive only checked host dependency ...
                    i = dep.launch_check(now, ref_check, dependent=True)
                    # i = dep.launch_check(now, ref_check)
                    if i is not None:
                        checks.append(i)
                # else:
                # print("DBG: **************** The state is FRESH",)
                # dep.host_name, time.asctime(time.localtime(dep.last_state_update))
        return checks

    # Main scheduling function
    # If a check is in progress, or active check are disabled, do
    # not schedule a check.
    # The check interval change with HARD state or not:
    # SOFT: retry_interval
    # HARD: check_interval
    # The first scheduling is evenly distributed, so all checks
    # are not launched at the same time.
    #
    # TODO: should all check types be forced ?
    def schedule(self, force=False, force_time=None):
        self.schedule_state_check(force, force_time)
        types = [t for t in self.check_variants if t != self.default_check_variant]
        for check_variant in types:
            self.schedule_standard_check(check_variant, force, force_time)

    # Host/service state scheduling function
    # If a check is in progress, or active check are disabled, do
    # not schedule a check.
    # The check interval change with HARD state or not:
    # SOFT: retry_interval
    # HARD: check_interval
    # The first scheduling is evenly distributed, so all checks
    # are not launched at the same time.
    def schedule_state_check(self, force=False, force_time=None):
        # if last_chk == 0 put in a random way so all checks
        # are not in the same time

        # next_chk il already set, do not change
        # unless we force the check or the time
        if self.is_in_checking() and not (force or force_time):
            return None

        cls = self.__class__

        # if no active check and no force, no check
        if self.state_type == 'HARD' or self.retry_interval == 0:
            interval = self.check_interval * cls.interval_length
        else:  # TODO: if no retry_interval?
            interval = self.retry_interval * cls.interval_length

        if not (self.active_checks_enabled and cls.execute_checks or force):
            return None

        # If check_interval is 0, we should not add it for a service
        # but suppose a 5min sched for hosts
        if interval == 0 and not force:
            if cls.my_type == 'service':
                return None
            else:  # host
                self.check_interval = 300 / cls.interval_length

        # Interval change is in a HARD state or not
        # If the retry is 0, take the normal value

        self.next_chk = self.get_next_check_time(
            interval, self.next_chk, self.check_period, force, force_time)

        # If next time is None, do not go
        if self.next_chk is None:
            # Nagios do not raise it, I'm wondering if we should
            return None

        # Get the command to launch, and put it in queue
        self.launch_check(self.next_chk, force=force)

    # Maintenance watch scheduling function
    def schedule_standard_check(self, check_variant, force=False, force_time=None):
        cls = self.__class__
        # if last_chk == 0 put in a random way so all checks
        # are not in the same time

        # TODO: ensure check interval is set
        # If checks for variant are not enabled, do not schedule any check
        checks_enabled = getattr(self, "%s_checks_enabled" % check_variant)
        if not checks_enabled:
            return None

        # Checks if checks are enabled or forced
        if not (self.active_checks_enabled and cls.execute_checks or force):
            return None

        # If already in checking, do not schedule it twice
        in_checking = self.is_in_checking(check_variant)
        if in_checking and not (force or force_time):
            return None


        # Nothing to launch: is_correct() gave a warning for it
        command = getattr(self, "%s_check_command" % check_variant)
        if not command or not command.is_valid():
            return None

        check_period = getattr(self, "%s_check_period" % check_variant)
        interval = self.get_standard_check_interval(check_variant)

        # Defines next check timestamp
        nchk_attr = "next_%s_chk" % check_variant
        next_check = getattr(self, nchk_attr)
        next_check = self.get_next_check_time(
            interval, next_check, check_period, force, force_time)
        setattr(self, nchk_attr, next_check)

        # If next time is None, do not go
        if next_check is None:
            # Nagios do not raise it, I'm wondering if we should
            return None

        # Get the command to launch, and put it in queue
        self.launch_check(next_check, force=force, check_variant=check_variant)

    def get_standard_check_interval(self, check_variant):
        """Return the seconds between two checks of a variant, in its current state."""
        interval = getattr(self, "%s_check_interval" % check_variant)
        retry_interval = getattr(self, "%s_retry_interval" % check_variant)
        if getattr(self, "%s_state_id" % check_variant) != 0 and retry_interval != 0:
            interval = retry_interval
        # Without an interval, the command would be launched again as soon as it ends
        return interval * self.__class__.interval_length if interval > 0 else 300

    def forget_checks_too_far(self):
        """Plan again the restored checks that are later than one interval from now.

        The clock of the scheduler that saved them was ahead, or the interval was longer: as
        a check in the future is kept, nothing would look at this object until then.
        """
        cls = self.__class__
        interval = max(self.check_interval, self.retry_interval) * cls.interval_length or 300
        checks = [('next_chk', interval, self.check_period)]
        for variant in self.check_variants:
            if variant != self.default_check_variant:
                checks.append(('next_%s_chk' % variant, self.get_standard_check_interval(variant),
                               getattr(self, '%s_check_period' % variant)))
        for name, interval, period in checks:
            last = time.time() + interval
            if (getattr(self, name) or 0) > last:
                if period:
                    last = period.get_next_valid_time_from_t(last)
                if last is not None and getattr(self, name) > last:
                    setattr(self, name, 0)

    def get_next_check_time(self, interval, next_chk, chk_period=None,
                            force=False, force_time=None):
        cls = self.__class__
        now = time.time()
        was_scheduled = next_chk is not None

        # Determine when a new check (randomize and distribute next check time)
        # or recurring check should happen.
        if next_chk == 0:
            # At the start, we cannot have an interval more than cls.max_check_spread
            # is service_max_check_spread or host_max_check_spread in config
            interval = min(interval, cls.max_check_spread *
                           cls.interval_length)
            time_add = interval * random.uniform(0.0, 1.0)
        else:
            time_add = interval

        # Do the actual Scheduling now

        # If not force_time, try to schedule
        if force_time is None:

            # Do not calculate next_chk based on current time, but
            # based on the last check execution time.
            # Important for consistency of data for trending.
            if next_chk == 0 or next_chk is None:
                next_chk = now

            # If the neck_chk is already in the future, do not touch it.
            # But if == 0, schedule it too
            if next_chk <= now:
                # maybe we do not have a check_period, if so, take always
                # good (24x7)
                if chk_period:
                    next_chk = chk_period.get_next_valid_time_from_t(
                        next_chk + time_add)
                else:
                    next_chk = int(next_chk + time_add)

            # Maybe we load next_chk from retention and  the
            # value of the next_chk is still the past even
            # after add an interval
            if next_chk is not None and next_chk < now:
                interval = min(interval, cls.max_check_spread *
                               cls.interval_length)
                time_add = interval * random.uniform(0.0, 1.0)

                # if we got a check period, use it, if now, use now
                if chk_period:
                    next_chk = chk_period.get_next_valid_time_from_t(
                        now + time_add)
                else:
                    next_chk = int(now + time_add)
            # else: keep the next_chk value in the future

            # The period has no future valid time: there is nothing to schedule. Say it once,
            # not at each result. An empty period (like "none") is a choice, not a problem.
            if next_chk is None and was_scheduled:
                log = logger.warning if chk_period.dateranges else logger.info
                log("[%s::%s] no valid time within a year in the period '%s', "
                    "no check is scheduled",
                    self.my_type, self.get_full_name(), chk_period.get_name())
        else:
            next_chk = int(force_time)

        return next_chk


    # If we've got a system time change, we need to compensate it
    # If modify all past value. For active one like next_chk, it's the current
    # checks that will give us the new value
    def compensate_system_time_change(self, difference):
        # We only need to change some value
        for p in on_time_change_update:
            val = getattr(self, p)  # current value
            # Do not go below 1970 :)
            val = max(0, val + difference)  # diff may be negative
            setattr(self, p, val)


    # What the configuration says for the properties that an external command changed. Never
    # change this dict, give another one to the item
    configuration_values = {}

    def get_modattr_property(self, modattr):
        """Return the name of the property for a key of DICT_MODATTR."""
        prop = DICT_MODATTR[modattr].attribute
        if prop.startswith('obsess_over_'):
            return 'obsess_over_%s' % self.my_type
        return prop

    def set_modified(self, modattr):
        """Set a bit of ``modified_attributes``, just before the change of its property."""
        prop = self.get_modattr_property(modattr)
        if prop not in self.configuration_values:
            value = getattr(self, prop, None)
            self.configuration_values = dict(self.configuration_values, **{
                prop: dict(value) if prop == 'customs' else value})
        self.modified_attributes |= DICT_MODATTR[modattr].value

    def reset_modified(self, modattr):
        """Remove a bit of ``modified_attributes``: the configuration is used again."""
        prop = self.get_modattr_property(modattr)
        if prop in self.configuration_values:
            values = dict(self.configuration_values)
            setattr(self, prop, values.pop(prop))
            self.configuration_values = values
        if prop == 'customs':
            self.modified_customs = {}
        elif prop == 'notification_period':
            self.plan_waiting_notifications()
        self.modified_attributes &= ~DICT_MODATTR[modattr].value


    # For disabling active checks, we need to set active_checks_enabled
    # to false, but also forget the checks that are planned or running, so the
    # effect is immediate. They get no result: nothing was checked, so neither
    # the state nor the attempt may change (Nagios does the same).
    def disable_active_checks(self):
        self.active_checks_enabled = False
        for c in list(self.checks_in_progress):
            # The result of this one is already there, and it can be a passive one
            if c.status == 'waitconsume':
                continue
            # The checks that wait for this one must not wait any more
            c.status = 'havetoresolvedep' if c.depend_on_me else 'zombie'
            self.remove_in_progress_check(c)


    def get_current_exit_status(self):
        """Return the exit status of a check that would give the current state again."""
        state_id = self.state_id
        # The state of an impact is not the one of its last check
        if self.__class__.enable_problem_impacts_states_change and self.is_impact and \
                not self.state_changed_since_impact:
            state_id = self.state_id_before_impact
        # A host is DOWN with 2. With 1, that is its state_id, it can be UP: see
        # consume_state_result()
        if self.my_type == 'host' and state_id != 0:
            return 2
        return state_id


    def remove_in_progress_check(self, c):
        # The check is consumed, update the in_checking properties
        if c in self.checks_in_progress:
            self.checks_in_progress.remove(c)


    def is_in_checking(self, check_variant=None):
        if check_variant is None:
            check_variant = self.default_check_variant
        return len(self.get_checks_in_progress(check_variant)) != 0


    def get_checks_in_progress(self, check_variant=None):
        if check_variant is None:
            check_variant = self.default_check_variant
        return [c for c in self.checks_in_progress
                if c.check_variant == check_variant]


    def get_waiting_results(self):
        """Return the results that the main loop of the scheduler did not read yet, in their
        order."""
        return [c for c in self.get_checks_in_progress() if c.status == 'waitconsume']


    def has_unread_passive_result(self):
        # The value of a trigger is for the result before it
        return any(not c.from_trigger for c in self.get_waiting_results())


    # Del just a notification that is returned
    def remove_in_progress_notification(self, n):
        if n.id in self.notifications_in_progress:
            n.status = 'zombie'
            del self.notifications_in_progress[n.id]


    # The state changed: we do not need ours currents pending notifications,
    # so we zombify them and clean our list. But not the ones of an event of this moment, like
    # the flapping that this change of state starts.
    def remove_in_progress_notifications(self):
        now = time.time()
        for n in list(self.notifications_in_progress.values()):
            if n.type in ('PROBLEM', 'RECOVERY') or not n.is_launchable(now):
                if n.type == 'RECOVERY' and n.contact and n.status == 'scheduled':
                    # No reactionner took it: he still believes that the problem is there
                    self.notified_contacts.add(n.contact)
                self.remove_in_progress_notification(n)


    # The flapping starts or stops. A problem that it blocks is still to be notified after it.
    def remove_flapping_notifications(self):
        for n in list(self.notifications_in_progress.values()):
            if n.type.startswith('FLAPPING'):
                self.remove_in_progress_notification(n)


    # The macros as environment variables, only if it is asked
    def get_command_env(self, command_call, data):
        if self.__class__.enable_environment_macros or command_call.enable_environment_macros:
            return MacroResolver().get_env_macros(data)
        return {}


    # Get a event handler if item got an event handler
    # command. It must be enabled locally and globally
    def get_event_handlers(self, externalcmd=False):
        cls = self.__class__

        # The external command always pass
        # if not, only if we enable them (auto launch)
        if (not self.event_handler_enabled or not cls.enable_event_handlers) and not externalcmd:
            return

        # If we do not force and we are in downtime, bailout
        # if the no_event_handlers_during_downtimes is 1 in conf
        if cls.no_event_handlers_during_downtimes and \
                not externalcmd and self.in_scheduled_downtime:
            return

        if self.event_handler is not None:
            event_handler = self.event_handler
        elif cls.global_event_handler is not None:
            event_handler = cls.global_event_handler
        else:
            return

        m = MacroResolver()
        data = self.get_data_for_event_handler()
        cmd = m.resolve_command(event_handler, data)
        rt = event_handler.reactionner_tag
        e = EventHandler(cmd, timeout=cls.event_handler_timeout,
                         env=self.get_command_env(event_handler, data),
                         ref=self, reactionner_tag=rt)
        # print("DBG: Event handler call created")
        # print("DBG: ",e.__dict__)
        self.raise_event_handler_log_entry(event_handler)

        # ok we can put it in our temp action queue
        self.actions.append(e)

    # Get a event handler from a snapshot command
    def get_snapshot(self):
        # We should have a snapshot_command, to be enabled and of course
        # in the good time and state :D
        if self.snapshot_command is None:
            return

        if not self.snapshot_enabled:
            return

        # look at if one state is matching the criteria
        boolmap = [self.is_state(s) for s in self.snapshot_criteria]
        if True not in boolmap:
            return

        # Time based checks now, we should be in the period and not too far
        # from the last_snapshot
        now = int(time.time())
        cls = self.__class__
        if self.last_snapshot > now - self.snapshot_interval * cls.interval_length:  # too close
            return

        # no period means 24x7 :)
        if self.snapshot_period is not None and not self.snapshot_period.is_time_valid(now):
            return

        cls = self.__class__
        m = MacroResolver()
        data = self.get_data_for_event_handler()
        cmd = m.resolve_command(self.snapshot_command, data)
        rt = self.snapshot_command.reactionner_tag
        e = EventHandler(cmd, timeout=cls.event_handler_timeout,
                         env=self.get_command_env(self.snapshot_command, data),
                         ref=self, reactionner_tag=rt, is_snapshot=True)
        self.raise_snapshot_log_entry(self.snapshot_command)

        # we save the time we launch the snap
        self.last_snapshot = now

        # ok we can put it in our temp action queue
        self.actions.append(e)

    def reprocess_state(self):
        """
        Resets object state after retention has been reloaded
        """
        # Processes the downtime depth from the currently active downtimes
        self.reprocess_ack_and_downtimes_state()
        # Enforces the problem/impact attributes processing if the feature is
        # enabled

        enable_problem_impact = getattr(
            self,
            "enable_problem_impacts_states_change",
            False
        )
        reprocess_problem_impact = getattr(
            self,
            "enable_problem_impacts_states_reprocessing",
            False
        )
        if enable_problem_impact is True and reprocess_problem_impact is True:
            self.reprocess_problem_impact_state()

    def reprocess_ack_and_downtimes_state(self):
        """
        Force the evaluation of scheduled_downtime_depth and in_scheduled_downtime
        attributes
        """
        self.scheduled_downtime_depth = 0
        for dt in self.downtimes:
            if dt.in_scheduled_downtime():
                self.scheduled_downtime_depth += 1
        if self.scheduled_downtime_depth > 0:
            self.in_scheduled_downtime = True
        else:
            self.in_scheduled_downtime = False
        if getattr(self, "acknowledgement", None) is not None:
            self.problem_has_been_acknowledged = True
        else:
            self.problem_has_been_acknowledged = False

    def reprocess_problem_impact_state(self):
        """
        Resets the problem/impact related attributes, which are reprocess to their
        default value after the retention data has been reloaded.
        """
        no_action = self.is_no_action_dependent()

        if not no_action and self.state_id != 0 and self.state_type == "HARD":
            self.set_myself_as_problem(False)
        # We recheck just for network_dep. Maybe we are just unreachable
        # and we need to override the state_id
        self.check_and_set_unreachability()

    # Whenever a non-ok hard state is reached, we must check whether this
    # host/service has a flexible downtime waiting to be activated
    def check_for_flexible_downtime(self):
        for dt in self.downtimes:
            # activate flexible downtimes (do not activate triggered downtimes)
            if dt.fixed is False and dt.is_in_effect is False and \
                    dt.start_time <= self.last_chk and \
                    self.state_id != 0 and dt.trigger_id == 0:
                dt.enter()

    # UNKNOWN during a HARD state are not so important, and they should
    # not raise notif about it
    def update_hard_unknown_phase_state(self):
        self.was_in_hard_unknown_reach_phase = self.in_hard_unknown_reach_phase

        # We do not care about SOFT state at all
        # and we are sure we are no more in such a phase
        if self.state_type != 'HARD' or self.last_state_type != 'HARD':
            self.in_hard_unknown_reach_phase = False

        # So if we are not in already in such a phase, we check for
        # a start or not. So here we are sure to be in a HARD/HARD following
        # state
        if not self.in_hard_unknown_reach_phase:
            if self.state == 'UNKNOWN' and self.last_state != 'UNKNOWN' \
                    or self.state == 'UNREACHABLE' and self.last_state != 'UNREACHABLE':
                self.in_hard_unknown_reach_phase = True
                # We also backup with which state we was before enter this phase
                self.state_before_hard_unknown_reach_phase = self.last_state
                return
        else:
            # if we were already in such a phase, look for its end
            if self.state != 'UNKNOWN' and self.state != 'UNREACHABLE':
                self.in_hard_unknown_reach_phase = False

        # If we just exit the phase, look if we exit with a different state
        # than we enter or not. If so, lie and say we were not in such phase
        # because we need so to raise a new notif
        if not self.in_hard_unknown_reach_phase and self.was_in_hard_unknown_reach_phase:
            if self.state != self.state_before_hard_unknown_reach_phase:
                self.was_in_hard_unknown_reach_phase = False


    # consume a check return and send action in return
    # main function of reaction of checks like raise notifications
    def consume_result(self, c):
        if c.check_variant == self.default_check_variant:
            return self.consume_state_result(c)
        elif c.check_variant == 'maintenance':
            return self.consume_maintenance_result(c)

    # consume a check return and send action in return
    # main function of reaction of checks like raise notifications
    # Special case:
    # is_flapping: immediate notif when problem
    # is_in_scheduled_downtime: no notification
    # is_volatile: notif immediately (service only)
    def consume_state_result(self, c):
        OK_UP = self.__class__.ok_up  # OK for service, UP for host

        # We check for stalking if necessary
        # so if check is here
        self.manage_stalking(c)

        # Latency can be <0 is we get a check from the retention file
        # so if <0, set 0
        try:
            self.latency = max(0, c.check_time - c.t_to_go)
        except TypeError:
            pass

        # Ok, the first check is done
        self.has_been_checked = 1

        # Now get data from check
        self.execution_time = c.execution_time
        self.u_time = c.u_time
        self.s_time = c.s_time
        self.last_chk = int(c.check_time)

        # Get output and forgot bad UTF8 values for simple str ones
        # (we can get already unicode with external commands)
        self.output = c.output
        self.long_output = c.long_output

        # Set the check result type also in the host/service
        # 0 = result came from an active check
        # 1 = result came from a passive check
        self.check_type = c.check_type

        # Get the perf_data only if we want it in the configuration
        if self.__class__.process_performance_data and self.process_perf_data:
            self.last_perf_data = self.perf_data
            self.perf_data = c.perf_data

        # Before setting state, modulate them
        for rm in self.resultmodulations:
            if rm is not None:
                c.exit_status = rm.module_return(c.exit_status)

        # By design modulation: if we got a host, we should look at the
        # use_aggressive_host_checking flag we should module 1 (warning return):
        # 1 & agressive => DOWN/2
        # 1 & !agressive => UP/0
        cls = self.__class__
        if c.exit_status == 1 and cls.my_type == 'host':
            if cls.use_aggressive_host_checking:
                c.exit_status = 2
            else:
                c.exit_status = 0

        # If we got a bad result on a normal check, and we have dep,
        # we raise dep checks
        # put the actual check in waitdep and we return all new checks
        if c.exit_status != 0 and c.status == 'waitconsume' and len(self.act_depend_of) != 0:
            c.status = 'waitdep'
            # Make sure the check know about his dep
            # C is my check, and he wants dependencies
            checks_id = self.raise_dependencies_check(c)
            for check_id in checks_id:
                # Get checks_id of dep
                c.depend_on.append(check_id)
            # Ok, no more need because checks are not
            # take by host/service, and not returned

        # remember how we was before this check
        self.last_state_type = self.state_type

        self.set_state_from_exit_status(c.exit_status)

        # Set return_code to exit_status to fill the value in broks
        self.return_code = c.exit_status

        # we change the state, do whatever we are or not in
        # an impact mode, we can put it
        self.state_changed_since_impact = True

        # The check is consumed, update the in_checking properties
        self.remove_in_progress_check(c)

        # C is a check and someone wait for it
        if c.status == 'waitconsume' and c.depend_on_me != []:
            c.status = 'havetoresolvedep'

        # if finish, check need to be set to a zombie state to be removed
        # it can be change if necessary before return, like for dependencies
        if c.status == 'waitconsume' and c.depend_on_me == []:
            c.status = 'zombie'

        # Use to know if I am the root problem or not
        no_action = False

        # C was waitdep, but now all dep are resolved, so check for deps
        if c.status == 'waitdep':
            if c.depend_on_me != []:
                c.status = 'havetoresolvedep'
            else:
                c.status = 'zombie'
            # Check deps
            no_action = self.is_no_action_dependent()
            # We recheck just for network_dep. Maybe we are just unreachable
            # and we need to override the state_id
            self.check_and_set_unreachability()

        # OK following a previous OK. perfect if we were not in SOFT
        if c.exit_status == 0 and self.last_state in (OK_UP, 'PENDING'):
            # print("Case 1 (OK following a previous OK):)
            # code:%s last_state:%s" % (c.exit_status, self.last_state)
            self.unacknowledge_problem()
            # action in return can be notification or other checks (dependencies)
            if (self.state_type == 'SOFT') and self.last_state != 'PENDING':
                if self.is_max_attempts() and self.state_type == 'SOFT':
                    self.state_type = 'HARD'
                else:
                    self.state_type = 'SOFT'
            else:
                self.attempt = 1
                self.state_type = 'HARD'

        # OK following a NON-OK.
        elif c.exit_status == 0 and self.last_state not in (OK_UP, 'PENDING'):
            self.unacknowledge_problem()
            # print("Case 2 (OK following a NON-OK):)
            #  code:%s last_state:%s" % (c.exit_status, self.last_state)
            if self.state_type == 'SOFT':
                # OK following a NON-OK still in SOFT state
                if not c.is_dependent():
                    self.add_attempt()
                self.raise_alert_log_entry()
                # Eventhandler gets OK;SOFT;++attempt, no notification needed
                self.get_event_handlers()
                # Internally it is a hard OK
                self.state_type = 'HARD'
                self.attempt = 1
            elif self.state_type == 'HARD':
                # OK following a HARD NON-OK
                self.raise_alert_log_entry()
                # Eventhandler and notifications get OK;HARD;maxattempts
                # Ok, so current notifications are not needed, we 'zombie' them
                self.remove_in_progress_notifications()
                if not no_action:
                    self.create_notifications('RECOVERY')
                self.get_event_handlers()
                # Internally it is a hard OK
                self.state_type = 'HARD'
                self.attempt = 1

                # self.update_hard_unknown_phase_state()
                # I'm no more a problem if I was one
                self.no_more_a_problem()

        # Volatile part
        # Only for service
        elif c.exit_status != 0 and getattr(self, 'is_volatile', False):
            # print("Case 3 (volatile only)")
            # There are no repeated attempts, so the first non-ok results
            # in a hard state
            self.attempt = 1
            self.state_type = 'HARD'
            # status != 0 so add a log entry (before actions that can also raise log
            # it is smarter to log error before notification)
            self.raise_alert_log_entry()
            self.check_for_flexible_downtime()
            self.notify_problem(c)
            # Ok, event handlers here too
            self.get_event_handlers()

            # PROBLEM/IMPACT
            # I'm a problem only if I'm the root problem,
            # so not no_action:
            if not no_action:
                self.set_myself_as_problem()

        # NON-OK follows OK. Everything was fine, but now trouble is ahead
        elif c.exit_status != 0 and self.last_state in (OK_UP, 'PENDING'):
            # print("Case 4: NON-OK follows OK: code:%s last_state:%s" %)
            #  (c.exit_status, self.last_state)
            # This is the first NON-OK result, even if it is the first of all (PENDING)
            self.attempt = 1
            if self.is_max_attempts():
                # if max_attempts == 1 we're already in deep trouble
                self.state_type = 'HARD'
                self.raise_alert_log_entry()
                self.check_for_flexible_downtime()
                self.notify_problem(c)
                # Oh? This is the typical go for a event handler :)
                self.get_event_handlers()

                # PROBLEM/IMPACT
                # I'm a problem only if I'm the root problem,
                # so not no_action:
                if not no_action:
                    self.set_myself_as_problem()

            else:
                # Initiate the SOFT-sequence
                # Also launch the event handler, he might fix it.
                self.state_type = 'SOFT'
                self.raise_alert_log_entry()
                self.get_event_handlers()

        # If no OK in a no OK: if hard, still hard, if soft,
        # check at self.max_check_attempts
        # when we go in hard, we send notification
        elif c.exit_status != 0 and self.last_state != OK_UP:
            # print("Case 5 (no OK in a no OK): code:%s last_state:%s state_type:%s" %)
            # (c.exit_status, self.last_state,self.state_type)
            if self.state_type == 'SOFT':
                if not c.is_dependent():
                    self.add_attempt()
                if self.is_max_attempts():
                    # Ok here is when we just go to the hard state
                    self.state_type = 'HARD'
                    self.raise_alert_log_entry()
                    # There is a request in the Nagios trac to enter downtimes
                    # on soft states which does make sense. If this becomes
                    # the default behavior, just move the following line
                    # into the else-branch below.
                    self.check_for_flexible_downtime()
                    self.notify_problem(c)
                    # So event handlers here too
                    self.get_event_handlers()

                    # PROBLEM/IMPACT
                    # I'm a problem only if I'm the root problem,
                    # so not no_action:
                    if not no_action:
                        self.set_myself_as_problem()

                else:
                    self.raise_alert_log_entry()
                    # eventhandler is launched each time during the soft state
                    self.get_event_handlers()

            else:
                # Send notifications whenever the state has changed. (W -> C)
                # but not if the current state is UNKNOWN (hard C-> hard U -> hard C should
                # not restart notifications)
                if self.state != self.last_state:
                    self.update_hard_unknown_phase_state()
                    # print(self.last_state, self.last_state_type, self.state_type, self.state)
                    if not self.in_hard_unknown_reach_phase and not \
                            self.was_in_hard_unknown_reach_phase:
                        self.unacknowledge_problem_if_not_sticky()
                        self.raise_alert_log_entry()
                        self.notify_problem(c)

                elif self.in_scheduled_downtime_during_last_check is True and \
                        self.notification_interval != 0:
                    # during the last check i was in a downtime. but now
                    # the status is still critical and notifications
                    # are possible again. send an alert immediately
                    # Without interval, only if nobody got it: see just below
                    self.notify_problem(c)

                # What blocked the notification may be over: try again
                self.confirm_problem_notification(c)

                # PROBLEM/IMPACT
                # Forces problem/impact registration even if no state change
                # was detected as we may have a non OK state restored from
                # retetion data. This way, we rebuild problem/impact hierarchy.
                # I'm a problem only if I'm the root problem,
                # so not no_action:
                if not no_action:
                    self.set_myself_as_problem()

        self.update_hard_unknown_phase_state()
        # Reset this flag. If it was true, actions were already taken
        self.in_scheduled_downtime_during_last_check = False

        # now is the time to update state_type_id
        # and our last_hard_state
        if self.state_type == 'HARD':
            self.state_type_id = 1
            self.last_hard_state = self.state
            self.last_hard_state_id = self.state_id
        else:
            self.state_type_id = 0

        # Fill last_hard_state_change to now
        # if we just change from SOFT->HARD or
        # in HARD we change of state (Warning->critical, or critical->ok, etc etc)
        if self.state_type == 'HARD' and \
                (self.last_state_type == 'SOFT' or self.last_state != self.state):
            self.last_hard_state_change = int(time.time())

        # update event/problem-counters
        self.update_event_and_problem_id()

        # Now launch trigger if need. If it's from a trigger raised check,
        # do not raise a new one
        if not c.from_trigger:
            self.eval_triggers()
        if c.from_trigger or not c.from_trigger and \
                len([t for t in self.triggers if t.trigger_broker_raise_enabled]) == 0:
            self.broks.append(self.get_check_result_brok())

        self.get_obsessive_compulsive_processor_command()
        self.get_perfdata_command()
        # Also snapshot if need :)
        self.get_snapshot()

    def consume_maintenance_result(self, c):
        # The check is consumed, update the in_checking properties
        self.remove_in_progress_check(c)

        # Get data from check
        self.last_maintenance_chk = int(c.check_time)
        self.maintenance_check_output = c.output

        # Only the code 2 means maintenance: without a clear answer, the item is in
        # production and its problems are notified
        if c.in_timeout is True:
            logger.warning(
                "[%s] maintenance check went in timeout, result ignored" %
                self.get_full_name())
        elif c.exit_status == 0:
            self.set_maintenance_state(False)
        elif c.exit_status == 2:
            self.maintenance_confirmed_at = int(time.time())
            self.set_maintenance_state(True)
        else:
            logger.error(
                "[%s] got an invalid return code (%s) from maintenance check "
                "command %s, defaulting to production state. Its output: %s",
                self.get_full_name(), c.exit_status,
                self.maintenance_last_check_command, c.output)
            self.set_maintenance_state(False)

        if c.status == 'waitconsume':
            c.status = 'zombie'

    def set_maintenance_state(self, in_maintenance):
        self.maintenance_state = "MAINTENANCE" if in_maintenance else "PRODUCTION"
        self.maintenance_state_id = 1 if in_maintenance else 0
        if self.maintenance_state_id != self.last_maintenance_state_id:
            self.last_maintenance_state_change = time.time()
            self.raise_alert_log_entry("maintenance")
        self.last_maintenance_state = self.maintenance_state
        self.last_maintenance_state_id = self.maintenance_state_id

    def get_maintenance_deadline(self, program_start):
        """Return when the maintenance ends if no maintenance check confirms it before.

        The next check can wait for the start of maintenance_check_period. After it, the
        results of two checks can be lost. After a restart, the checks have the same time.
        """
        interval = max(self.maintenance_check_interval, self.maintenance_retry_interval)
        interval = interval * self.__class__.interval_length if interval > 0 else 300
        next_check = max(self.maintenance_confirmed_at, program_start) + interval
        if self.maintenance_check_period:
            period = self.maintenance_check_period
            next_check = period.get_next_valid_time_from_t(next_check) or next_check
        return next_check + 2 * interval

    def check_maintenance_deadline(self, now, program_start):
        """Go back to production when nothing says any more that the item is in maintenance."""
        if self.maintenance_state_id != 1:
            return
        if not self.maintenance_checks_enabled:
            reason = "its maintenance checks are disabled"
        elif now > self.get_maintenance_deadline(program_start):
            since = self.maintenance_confirmed_at
            reason = "no maintenance check confirmed the maintenance since %s" % (
                format_date(since) if since else "the start of the scheduler")
        else:
            return
        logger.warning("[%s] back to production: %s", self.get_full_name(), reason)
        self.set_maintenance_state(False)

    def warn_maintenance_check_problems(self):
        """Say, when the configuration is checked, what is missing for the maintenance checks.

        Items.linkify_optional_commands already told of a missing command, and disabled them.
        """
        if self.maintenance_checks_enabled and self.maintenance_check_interval <= 0:
            logger.warning("[%s::%s] maintenance_check_interval is not set: "
                           "the maintenance check is launched every 5 minutes",
                           self.my_type, self.get_full_name())

    def update_event_and_problem_id(self):
        OK_UP = self.__class__.ok_up  # OK for service, UP for host
        if (self.state != self.last_state and self.last_state != 'PENDING' or
                self.state != OK_UP and self.last_state == 'PENDING'):
            SchedulingItem.current_event_id += 1
            self.last_event_id = self.current_event_id
            self.current_event_id = SchedulingItem.current_event_id
            # now the problem_id
            if self.state != OK_UP and self.last_state == 'PENDING':
                # broken ever since i can remember
                SchedulingItem.current_problem_id += 1
                self.last_problem_id = self.current_problem_id
                self.current_problem_id = SchedulingItem.current_problem_id
            elif self.state != OK_UP and self.last_state != OK_UP:
                # State transitions between non-OK states
                # (e.g. WARNING to CRITICAL) do not cause
                # this problem id to increase.
                pass
            elif self.state == OK_UP:
                # If the service is currently in an OK state,
                # this macro will be set to zero (0).
                self.last_problem_id = self.current_problem_id
                self.current_problem_id = 0
            else:
                # Every time a service (or host) transitions from
                # an OK or UP state to a problem state, a global
                # problem ID number is incremented by one (1).
                SchedulingItem.current_problem_id += 1
                self.last_problem_id = self.current_problem_id
                self.current_problem_id = SchedulingItem.current_problem_id

    # Just update the notification command by resolving Macros
    # And because we are just launching the notification, we can say
    # that this contact have been notified
    def update_notification_command(self, n):
        cls = self.__class__
        m = MacroResolver()
        data = self.get_data_for_notifications(n.contact, n)
        n.command = m.resolve_command(n.command_call, data)
        if cls.enable_environment_macros or n.enable_environment_macros:
            n.env = m.get_env_macros(data)

    # Since when we notify, for the escalations that are based on time. With notification_interval
    # 0 there is no escalation: the only message, even late, is for the normal contacts.
    def get_time_in_notification(self, n):
        return time.time() - n.creation_time if self.notification_interval else 0

    # See if an escalation is eligible at t and notif nb=n
    def is_escalable(self, n):
        cls = self.__class__

        in_notif_time = self.get_time_in_notification(n)

        # Check is an escalation match the current_notification_number
        for es in self.escalations:
            if es.is_eligible(n.t_to_go, self.state, n.notif_nb,
                              in_notif_time, cls.interval_length):
                return True

        return False

    # Give for a notification the next notification time
    # by taking the standard notification_interval or ask for
    # our escalation if one of them need a smaller value to escalade
    def get_next_notification_time(self, n):
        res = None
        now = time.time()
        cls = self.__class__

        # Look at the minimum notification interval
        notification_interval = self.notification_interval
        # and then look for currently active notifications, and take notification_interval
        # if filled and less than the self value
        in_notif_time = time.time() - n.creation_time
        for es in self.escalations:
            if es.is_eligible(n.t_to_go, self.state, n.notif_nb,
                              in_notif_time, cls.interval_length):
                if es.notification_interval != -1 and \
                        es.notification_interval < notification_interval:
                    notification_interval = es.notification_interval

        # So take the by default time, from the message that just left: like in Nagios, when
        # it should have left does not matter
        std_time = now + notification_interval * cls.interval_length

        # standard time is a good one
        res = std_time

        creation_time = n.creation_time
        in_notif_time = now - n.creation_time

        for es in self.escalations:
            # If the escalation was already raised, we do not look for a new "early start"
            if es.get_name() not in n.already_start_escalations:
                r = es.get_next_notif_time(std_time, self.state, creation_time, cls.interval_length)
                # If we got a real result (time base escalation), we add it
                if r is not None and now < r < res:
                    res = r

        # And we take the minimum of this result. Can be standard or escalation asked
        return res

    def notification_is_blocked_by_item(self, type, t_wished=None):
        """Say if a notification of this type can not leave now, with the period of t_wished."""
        if t_wished is None:
            t_wished = time.time()
        return not self.is_in_notification_period(t_wished) or \
            self.notification_is_blocked_now(type)

    def look_for_block(self, n, now):
        """Say if something else than the notification period blocks a "master" notification.

        Its date is kept in ``n.blocked_at``: the results that come from before the end of the
        block say nothing any more, see can_notify_now(). So it is asked regularly, not only
        when the notification must leave: see watch_block().

        Several short blocks, like a host that often loses one ping, do not start the wait of
        a message that is due again each time: ``n.free_time`` is the time without any block
        between them. Before the time of the message, each block needs its whole wait.
        """
        if not self.notification_is_blocked_now(n.type):
            if n.blocked_at and not n.free_since:
                n.free_since = now
            return False
        if n.free_since:
            n.free_time += now - n.free_since
            if not self.is_notification_due(n, now):
                n.free_time = 0
            n.free_since = 0
        n.blocked_at = now
        return True

    def watch_block(self, n, now):
        """Remember what blocks the "master" notification of a problem, even before its time.

        A block can start and end between the last result and the message. When the message is
        due, it leaves as soon as the wait is over: at the next try there may be another block.
        """
        if not self.look_for_block(n, now) and n.blocked_at and not n.is_launchable(now) and \
                self.is_notification_due(n, now) and now >= self.get_end_of_wait(n, now):
            n.t_to_go = int(now)

    def is_notification_due(self, n, now):
        return n.due_at <= now and self.is_in_notification_period(now)

    def can_notify_now(self, n, now):
        """Say if this "master" notification can be given to the contacts now.

        What blocked a problem is often its cause: the host is down, a maintenance is in
        progress. When it ends, the last result says nothing any more, so the next one
        decides, like in Nagios. See confirm_problem_notification().

        :param Notification n: the "master" notification
        :param float now: the current time
        """
        if not self.is_in_notification_period(now) or self.is_last_notification(n) or \
                self.look_for_block(n, now):
            return False
        if n.blocked_at:
            if now < self.get_end_of_wait(n, now):
                return False
            n.forget_block()
        return True

    def get_end_of_wait(self, n, now):
        """Return when a problem that was blocked is notified even without a new result, if
        nothing blocks it again.

        Nagios waits for ever. But if no active check is planned there may be no other result,
        and if there is one the poller may be lost. A check that waits for the start of the check
        period is too far: it is like none. A restart loses the result of the check in progress:
        the next one, one interval later, is only waited for if it comes soon.

        :param Notification n: the "master" notification, that nothing blocks now
        :param float now: the current time
        """
        cls = self.__class__
        wait = NOTIFICATION_WAIT_RESULT * cls.interval_length
        waiting_since = n.free_since - n.free_time
        far = max(n.blocked_at + self.check_interval * cls.interval_length, now + wait)
        for c in self.get_checks_in_progress():
            if c.t_to_go <= far:
                return max(waiting_since, c.t_to_go) + wait
        if self.notification_interval:
            wait = min(wait, self.notification_interval * cls.interval_length)
        return waiting_since + wait

    def is_in_notification_period(self, t):
        return self.notification_period is None or self.notification_period.is_time_valid(t)

    # One message is enough with notification_interval 0. The interval may be another one since
    # this message: the notifications in progress are in the retention.
    def is_last_notification(self, n):
        return self.notification_interval == 0 and n.contacts_notified

    def get_master_notifications(self, type):
        return [n for n in self.notifications_in_progress.values()
                if n.type == type and not n.contact]

    def get_problem_notification_time(self, now):
        """Return when a problem found now must be notified, whatever the period is.

        first_notification_delay counts from the HARD state, whatever the severities of the SOFT
        states were. Nagios counts from the first failure.
        """
        if self.current_notification_number != 0:
            return now
        cls = self.__class__
        # The last HARD state is updated after the notifications
        is_new = self.last_hard_state in (cls.ok_up, 'PENDING')
        hard_since = now if is_new else self.last_hard_state_change
        return max(now, hard_since + self.first_notification_delay * cls.interval_length)

    def notify_problem(self, c):
        """Notify a HARD problem that is new, or to tell again: its state is another one, the
        service is volatile, a downtime is over.

        If the first message still waits, it does not wait longer: first_notification_delay
        counts from the first HARD state of the problem. Else a problem that is told again at
        each result would never be notified.

        :param Check c: the check that gave this result
        """
        now = time.time()
        masters = self.get_master_notifications('PROBLEM')
        waiting = [n.due_at for n in masters if not n.contacts_notified]
        block = max([(n.blocked_at, n.free_since, n.free_time) for n in masters],
                    default=(0, 0, 0))
        self.remove_in_progress_notifications()
        t_wished = None
        if waiting:
            t_wished = max(now, min(waiting + [self.get_problem_notification_time(now)]))
        self.create_notifications('PROBLEM', t_wished)
        for n in self.get_master_notifications('PROBLEM'):
            (n.blocked_at, n.free_since, n.free_time) = block
        self.confirm_problem_notification(c)

    def is_result_doubtful(self, c):
        """Say if the host, or another dependency, came back while this check was running.

        A check of a host that is down can last one minute: its failure says nothing. A passive
        result has no duration.
        """
        # Its start is a date of the poller, whose clock can be wrong. If it is not between the
        # moment when the poller took the check and now, use this moment
        started_at, taken_at = c.check_time, getattr(c, 'polled_at', 0)
        if not taken_at <= started_at <= time.time():
            started_at = taken_at
        return c.check_type == 0 and any(
            dep.last_state_change > started_at and dep.last_state != 'PENDING'
            for (dep, _, _, _, _) in self.act_depend_of)

    def confirm_problem_notification(self, c):
        """A new result confirms a HARD problem: its notification has not to wait any more.

        Such a problem has a "master" notification in progress, unless it is over. If there is
        none, create it again: the queue was too long (see Scheduler.clean_queues()), an older
        version removed it before the last save of the retention, or notification_interval
        is not 0 any more.

        :param Check c: the check that gave this result
        """
        now = time.time()
        masters = self.get_master_notifications('PROBLEM')
        doubtful = self.is_result_doubtful(c)
        for n in masters:
            if self.look_for_block(n, now):
                continue
            if doubtful:
                n.blocked_at = n.blocked_at or now
            elif n.blocked_at:
                n.forget_block()
                n.t_to_go = max(int(now), n.due_at)
        if masters or not self.is_in_notification_period(now):
            return
        if self.current_notification_number == 0:
            self.create_notifications('PROBLEM')
        elif self.notification_interval != 0:
            interval = self.notification_interval * self.__class__.interval_length
            self.create_notifications('PROBLEM', max(now, self.last_notification + interval))

    def plan_next_notification(self, n, now, sent):
        """Plan the next try of the "master" notification of a problem.

        It is over when a contact got it and it must not be repeated. As long as nobody got
        it, whatever the reason is, it is tried again, like in Nagios: at the start of the
        notification period, at the next result of the check (see confirm_problem_notification())
        and every few minutes.

        :param Notification n: the "master" notification
        :param float now: the current time
        :param sent: what was just sent to the contacts, empty if nobody got it
        :return: False if this notification is over
        """
        if sent:
            # notif_nb of the master notification was already current_notification_number+1
            self.current_notification_number = n.notif_nb
            n.contacts_notified = len(sent)
            n.forget_block()
            # The next result has not to tell again a problem that is known since the downtime
            self.in_scheduled_downtime_during_last_check = False
        if self.is_last_notification(n):
            return False
        if sent:
            n.t_to_go = n.due_at = self.get_next_notification_time(n)
        elif not self.is_in_notification_period(now):
            n.t_to_go = self.notification_period.get_next_valid_time_from_t(now)
        else:
            delay = NOTIFICATION_RETRY
            if self.notification_interval:
                delay = min(delay, self.notification_interval)
            n.t_to_go = now + delay * self.__class__.interval_length
        n.notif_nb = self.current_notification_number + 1
        # None: the period has no future valid time
        return n.t_to_go is not None

    def plan_waiting_notifications(self):
        """The notification period may be another one: do not wait for the start of the old one."""
        now = time.time()
        for n in self.notifications_in_progress.values():
            # Only the "master" ones, not the ones that already go to the contacts
            if n.contact or n.status != 'scheduled' or n.options & Notification.FORCED:
                continue
            t = max(now, n.due_at)
            if self.notification_period is not None:
                t = self.notification_period.get_next_valid_time_from_t(t)
            # None: the period has no future valid time, see plan_next_notification()
            n.t_to_go = t or n.t_to_go

    # Get all contacts (uniq) from eligible escalations
    def get_escalable_contacts(self, n):
        cls = self.__class__

        in_notif_time = self.get_time_in_notification(n)

        contacts = set()
        for es in self.escalations:
            if es.is_eligible(n.t_to_go, self.state, n.notif_nb,
                              in_notif_time, cls.interval_length):
                contacts.update(es.contacts)
                # And we tag this escalations as started now
                n.already_start_escalations.add(es.get_name())

        return list(contacts)

    # Create a "master" notification here, which will later
    # (immediately before the reactionner gets it) be split up
    # in many "child" notifications, one for each contact.
    def create_notifications(self, type, t_wished=None, author='', comment='', options=0):
        cls = self.__class__
        # A new problem: the custom notifications sent before it do not count
        if type == 'PROBLEM' and self.last_hard_state in (cls.ok_up, 'PENDING'):
            self.current_notification_number = 0
        # t_wished==None for the first notification launch after consume
        # here we must look at the self.notification_period
        if t_wished is None:
            t_wished = time.time()
            # if first notification, we must add first_notification_delay
            if type == 'PROBLEM':
                t_wished = self.get_problem_notification_time(t_wished)
            if self.notification_period is None:
                t = int(t_wished)
            else:
                t = self.notification_period.get_next_valid_time_from_t(t_wished)
        else:
            # We follow our order
            t = t_wished

        if type not in ('PROBLEM', 'RECOVERY') and not options & Notification.FORCED and \
                self.notification_is_blocked_by_item(type, t_wished) and \
                self.first_notification_delay == 0 and self.notification_interval == 0:
            # If notifications are blocked on the host/service level somehow
            # and repeated notifications are not configured,
            # we can silently drop this one. But not a problem: it may still
            # be there when it is possible to notify it. And a recovery ends
            # the problem for the contacts, even if they are not told.
            return
        if type == 'PROBLEM':
            # Create the notification with an incremented notification_number.
            # The current_notification_number  of the item itself will only
            # be incremented when this notification (or its children)
            # have actually be sent.
            next_notif_nb = self.current_notification_number + 1
        elif options & Notification.INCREMENT:
            next_notif_nb = self.current_notification_number + 1
        elif type == 'RECOVERY':
            # Recovery resets the notification counter to zero
            self.current_notification_number = 0
            next_notif_nb = self.current_notification_number
        else:
            # downtime/flap/etc do not change the notification number
            next_notif_nb = self.current_notification_number

        # The notification period has no future valid time: this notification can never be
        # sent. An empty period (like "none") is a choice, nothing to say about it.
        if t is None:
            if type == 'PROBLEM' and self.notification_period.dateranges:
                logger.warning("[%s::%s] no valid time within a year in the notification "
                               "period '%s', this problem is not notified", self.my_type,
                               self.get_full_name(), self.notification_period.get_name())
            return

        n = Notification(type, 'scheduled', 'VOID', None, self, None, t,
                         timeout=cls.notification_timeout,
                         notif_nb=next_notif_nb,
                         author=author, comment=comment, options=options)
        n.due_at = t_wished

        # Keep a trace in our notifications queue
        self.notifications_in_progress[n.id] = n
        # and put it in the temp queue for scheduler
        self.actions.append(n)

    # Change the number of problem notifications that are already sent
    def set_notification_number(self, number):
        self.current_notification_number = number
        # The "master" notifications in progress have the number of the next one
        for n in self.get_master_notifications('PROBLEM'):
            n.notif_nb = number + 1

    # In create_notifications we created a notification "template". When it's
    # time to hand it over to the reactionner, this master notification needs
    # to be split in several child notifications, one for each contact
    # To be more exact, one for each contact who is willing to accept
    # notifications of this type and at this time
    def scatter_notification(self, n):
        cls = self.__class__
        childnotifications = []
        escalated = False
        if n.contact:
            # only master notifications can be split up
            return []
        if n.type == 'RECOVERY':
            if self.first_notification_delay != 0 and len(self.notified_contacts) == 0:
                # Recovered during first_notification_delay. No notifications
                # have been sent yet, so we keep quiet
                contacts = []
            else:
                # The old way. Only send recover notifications to those contacts
                # who also got problem notifications
                contacts = list(self.notified_contacts)
        else:
            if n.options & Notification.BROADCAST:
                contacts = list(self.contacts)
                for es in self.escalations:
                    contacts.extend(c for c in es.contacts if c not in contacts)
            # Check is an escalation match. If yes, get all contacts from escalations
            elif self.is_escalable(n):
                contacts = self.get_escalable_contacts(n)
                escalated = True
            # else take normal contacts
            else:
                contacts = self.contacts

        for contact in contacts:
            # Get the property name for notif commands, like
            # service_notification_commands for service
            notif_commands = contact.get_notification_commands(cls.my_type)

            for cmd in notif_commands:
                rt = cmd.reactionner_tag
                child_n = Notification(n.type, 'scheduled', 'VOID', cmd, self,
                                       contact, n.t_to_go, escalated=escalated,
                                       timeout=cls.notification_timeout,
                                       notif_nb=n.notif_nb, reactionner_tag=rt,
                                       module_type=cmd.module_type,
                                       enable_environment_macros=cmd.enable_environment_macros,
                                       author=n.author, comment=n.comment, options=n.options)
                child_n.author_name = n.author_name
                child_n.author_alias = n.author_alias
                if n.options & Notification.FORCED or \
                        not self.notification_is_blocked_by_contact(child_n, contact):
                    # Update the notification with fresh status information
                    # of the item. Example: during the notification_delay
                    # the status of a service may have changed from WARNING to CRITICAL
                    self.update_notification_command(child_n)
                    self.raise_notification_log_entry(child_n)
                    self.notifications_in_progress[child_n.id] = child_n
                    childnotifications.append(child_n)

        return childnotifications

    # return a check to check the host/service
    # and return id of the check
    # Fred : passive only checked host dependency
    # With force, we give the check in progress if there is one, unless reuse is False
    def launch_check(self, t, ref_check=None, force=False, dependent=False,
                     check_variant=None, reuse=True):
        if check_variant is None:
            check_variant = self.default_check_variant

        # Fred : passive only checked host dependency
        if dependent and self.my_type == 'host' and \
                self.passive_checks_enabled and not self.active_checks_enabled:
            logger.debug("Host check is for a host that is only passively "
                         "checked (%s), do not launch the check !", self.host_name)
            return None

        # def launch_check(self, t, ref_check=None, force=False):
        c = None
        cls = self.__class__

        # the check is being forced, so we just replace next_chk time by now
        in_checking = self.is_in_checking(check_variant)

        # But not if it has its result, that waits for the main loop: a new result would replace
        # it, and nobody would run a forced check
        if force and in_checking and reuse:
            for c_in_progress in self.get_checks_in_progress(check_variant):
                if c_in_progress.status != 'waitconsume':
                    c_in_progress.t_to_go = time.time()
                    return c_in_progress.id

        # If I'm already in checking, Why launch a new check?
        # If ref_check_id is not None , this is a dependency_ check
        # If none, it might be a forced check, so OK, I do a new

        # Dependency check, we have to create a new check that will be launched only once (now)
        # Otherwise it will delay the next real check. this can lead to an infinite SOFT state.
        if not force and in_checking and ref_check is not None:
            # Another problem of this turn has just asked for one, that no poller has yet: it is
            # enough for both. If this host is down, each check gives an alert
            for asked in self.actions:
                if asked.is_a == 'check' and asked.status == 'scheduled' and \
                        asked.t_to_go <= t and asked.check_variant == check_variant:
                    asked.depend_on_me.append(ref_check)
                    return asked.id

            c_in_progress = self.get_checks_in_progress(check_variant)[0]  # 0 is OK because in_checking is True

            # c_in_progress has almost everything we need but we cant copy.deepcopy() it
            # we need another c.id
            command_line = c_in_progress.command
            timeout = c_in_progress.timeout
            poller_tag = c_in_progress.poller_tag
            env = c_in_progress.env
            module_type = c_in_progress.module_type
            check_variant = c_in_progress.check_variant
            priority = c_in_progress.priority

            c = Check('scheduled', command_line, self, t, ref_check,
                      timeout=timeout,
                      poller_tag=poller_tag,
                      env=env,
                      module_type=module_type,
                      check_variant=check_variant,
                      priority=priority,
                      dependency_check=True)

            self.actions.append(c)
            # print("Creating new check with new id : %d, old id : %d" % (c.id, c_in_progress.id))
            return c.id

        if force or check_variant != self.default_check_variant or \
                not self.is_no_check_dependent():
            # By default we will use our default check_command
            if check_variant == self.default_check_variant:
                check_command = self.check_command
                modulations = self.checkmodulations
            else:
                check_command = getattr(self, "%s_check_command" % check_variant)
                modulations = []

            # But if a checkway is available, use this one instead.
            # Take the first available
            for cw in modulations:
                c_cw = cw.get_check_command(t)
                if c_cw:
                    check_command = c_cw
                    break

            # Get the command to launch
            m = MacroResolver()
            data = self.get_data_for_checks()
            command_line = m.resolve_command(check_command, data)

            # remember it, for pure debuging purpose
            if check_variant == self.default_check_variant:
                self.last_check_command = command_line
            else:
                setattr(self, "%s_last_check_command" % check_variant, command_line)

            # By default env is void
            env = {}

            # And get all environment variables only if needed
            if cls.enable_environment_macros or check_command.enable_environment_macros:
                env = m.get_env_macros(data)

            # By default we take the global timeout, but we use the command one if it
            # define it (by default it's -1)
            timeout = cls.check_timeout
            if check_command.timeout != -1:
                timeout = check_command.timeout

            priority = check_command.priority

            # Make the Check object and put the service in checking
            # Make the check inherit poller_tag from the command
            # And reactionner_tag too
            c = Check('scheduled', command_line, self, t, ref_check,
                      timeout=timeout, poller_tag=check_command.poller_tag,
                      env=env, module_type=check_command.module_type,
                      check_variant=check_variant, priority=priority)

            # We keep a trace of all checks in progress
            # to know if we are in checking_or not
            self.checks_in_progress.append(c)

        # We need to put this new check in our actions queue
        # so scheduler can take it
        if c is not None:
            self.actions.append(c)
            return c.id
        # None mean I already take it into account
        return None

    # returns either 0 or a positive number
    # 0 == don't check for orphans
    # non-zero == number of secs that can pass before
    #             marking the check an orphan.
    def get_time_to_orphanage(self):
        # if disabled program-wide, disable it
        if not self.check_for_orphaned:
            return 0
        # otherwise, check what my local conf says
        if self.time_to_orphanage <= 0:
            return 0
        return self.time_to_orphanage

    # Get the perfdata command with macro resolved for this
    def get_perfdata_command(self):
        cls = self.__class__
        if not cls.process_performance_data or not self.process_perf_data:
            return

        if cls.perfdata_command is not None:
            m = MacroResolver()
            data = self.get_data_for_event_handler()
            cmd = m.resolve_command(cls.perfdata_command, data)
            reactionner_tag = cls.perfdata_command.reactionner_tag
            e = EventHandler(cmd, timeout=cls.perfdata_timeout,
                             ref=self, reactionner_tag=reactionner_tag)
            e.type = 'perfdata_command'

            # ok we can put it in our temp action queue
            self.actions.append(e)


    # Create the whole business rule tree
    # if we need it
    def create_business_rules(self, hosts, services, running=False):

        cmdCall = getattr(self, 'check_command', None)

        # If we do not have a command, we bailout
        if cmdCall is None:
            return

        # we get our based command, like
        # check_tcp!80 -> check_tcp
        cmd = cmdCall.call
        elts = cmd.split('!')
        base_cmd = elts[0]

        # If it's bp_rule, we got a rule :)
        if base_cmd == 'bp_rule':
            # print("Got rule", elts, cmd)
            self.got_business_rule = True
            rule = ''
            if len(elts) >= 2:
                rule = '!'.join(elts[1:])
            # Only (re-)evaluate the business rule if it has never been
            # evaluated before, or it contains a macro.
            if re.search(r"\$[\w\d_-]+\$", rule) or self.business_rule is None:
                data = self.get_data_for_checks()
                m = MacroResolver()
                rule = m.resolve_simple_macros_in_string(rule, data)
                prev = getattr(self, "processed_business_rule", "")

                if self.business_rule is not None and rule == prev:
                    # Business rule did not change (no macro was modulated)
                    return

                fact = DependencyNodeFactory(self)
                node = fact.eval_cor_pattern(rule, hosts, services, running)
                # print("got node", node)
                self.processed_business_rule = rule
                self.business_rule = node

    def get_business_rule_output(self):
        """
        Returns a status string for business rules based items formatted
        using business_rule_output_template attribute as template.

        The template may embed output formatting for itself, and for its child
        (dependant) itmes. Childs format string is expanded into the $( and )$,
        using the string between brackets as format string.

        Any business rule based item or child macros may be used. In addition,
        the $STATUS$, $SHORTSTATUS$ and $FULLNAME$ macro which name is common
        to hosts and services may be used to ease template writing.

        Caution: only childs in state not OK are displayed.

        Example:
          A business rule with a format string looking like
              "$STATUS$ [ $($TATUS$: $HOSTNAME$,$SERVICEDESC$ )$ ]"
          Would return
              "CRITICAL [ CRITICAL: host1,srv1 WARNING: host2,srv2  ]"
        """
        got_business_rule = getattr(self, 'got_business_rule', False)
        # Checks that the service is a business rule.
        if got_business_rule is False or self.business_rule is None:
            return ""
        # Checks that the business rule has a format specified.
        output_template = self.business_rule_output_template
        if not output_template:
            return ""
        m = MacroResolver()

        # Extracts children template strings
        elts = re.split(r"\$\((.*)\)\$", output_template, maxsplit=1)
        child_template_string = elts[1] if len(elts) > 1 else ""

        # Processes child services output
        children_output = ""
        ok_count = 0
        # Expands child items format string macros.
        items = self.business_rule.list_all_elements()
        for item in items:
            # Do not display children in OK state
            if item.last_hard_state_id == 0:
                ok_count += 1
                continue
            data = item.get_data_for_checks()
            children_output += m.resolve_text(child_template_string, data).strip()

        if ok_count == len(items):
            children_output = "all checks were successful."

        # Replaces children output string. It is a result, not a template: it can
        # contain backslashes, "$"... that mean nothing here.
        data = self.get_data_for_checks()
        output = m.resolve_text(elts[0], data)
        if len(elts) > 1:
            output += children_output + m.resolve_text(elts[2], data)
        return output.strip()


    # Processes business rule notifications behaviour. If all problems have
    # been acknowledged, no notifications should be sent if state is not OK.
    # By default, downtimes are ignored, unless explicitely told to be treated
    # as acknowledgements through with the business_rule_downtime_as_ack set.
    def business_rule_notification_is_blocked(self):
        # Walks through problems to check if all items in non ok are
        # acknowledged or in downtime period.
        acknowledged = 0
        for s in self.source_problems:
            if s.last_hard_state_id != 0:
                if s.problem_has_been_acknowledged:
                    # Problem hast been acknowledged
                    acknowledged += 1
                # Only check problems under downtime if we are
                # explicitely told to do so.
                elif self.business_rule_downtime_as_ack is True:
                    if s.scheduled_downtime_depth > 0:
                        # Problem is under downtime, and downtimes should be
                        # traeted as acknowledgements
                        acknowledged += 1
                    elif hasattr(s, "host") and s.host.scheduled_downtime_depth > 0:
                        # Host is under downtime, and downtimes should be
                        # traeted as acknowledgements
                        acknowledged += 1
        if acknowledged == len(self.source_problems):
            return True
        else:
            return False

    # We ask us to manage our own internal check,
    # like a business based one
    def manage_internal_check(self, hosts, services, c):
        # print("DBG, ask me to manage a check!")
        if c.command.startswith('bp_'):
            try:
                # Re evaluate the business rule to take into account macro
                # modulation.
                # Caution: We consider the that the macro modulation did not
                # change business rule dependency tree. Only Xof: values should
                # be modified by modulation.
                self.create_business_rules(hosts, services, running=True)
                state = self.business_rule.get_state()
                c.output = self.get_business_rule_output()
            except Exception as e:
                # Notifies the error, and return an UNKNOWN state.
                c.output = "Error while re-evaluating business rule: %s" % e
                logger.debug("[%s] Error while re-evaluating business rule:\n%s",
                             self.get_name(), traceback.format_exc())
                state = 3
        # _internal_host_up is for putting host as UP
        elif c.command == '_internal_host_up':
            state = 0
            c.execution_time = 0
            c.output = 'Host assumed to be UP'
        else:
            state = 3
            c.output = "Unknown internal command: %s" % c.command
        c.long_output = c.output
        c.check_time = time.time()
        c.exit_status = state
        # print("DBG, setting state", state)


    # If I'm a business rule service/host, I register myself to the
    # elements I will depend on, so They will have ME as an impact
    def create_business_rules_dependencies(self):
        if self.got_business_rule:
            # print("DBG: ask me to register me in my dependencies", self.get_name())
            elts = self.business_rule.list_all_elements()
            # I will register myself in this
            for e in elts:
                # print("I register to the element", e.get_name())
                # all states, every timeperiod, and inherit parents
                e.add_business_rule_act_dependency(self, ['d', 'u', 's', 'f', 'c', 'w'], None, True)
                # Enforces child hosts/services notification options if told to
                # do so (business_rule_(host|service)_notification_options)
                # set.
                if e.my_type == "host" and self.business_rule_host_notification_options:
                    e.notification_options = self.business_rule_host_notification_options
                if e.my_type == "service" and self.business_rule_service_notification_options:
                    e.notification_options = self.business_rule_service_notification_options

    # Go launch all our triggers
    def eval_triggers(self):
        for t in self.triggers:
            try:
                t.eval(self)
            except Exception as exp:
                logger.error(
                    "We got an exception from a trigger on %s for %s",
                    self.get_full_name(), traceback.format_exc()
                )
