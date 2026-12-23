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

"""
This class is an interface for Reactionner and Poller daemons
A Reactionner listens to a port for the configuration from the Arbiter
The conf contains the schedulers where actionners will gather actions.

The Reactionner keeps on listening to the Arbiter
(one a timeout)

If Arbiter wants it to have a new conf, the satellite forgets the previous
 Schedulers (and actions into) and takes the new ones.
"""

from multiprocessing import active_children, cpu_count
import os
import time
import logging
import pickle
from shinken.safepickle import SafeUnpickler
import traceback
import zlib
import base64
import threading

import bottle

from shinken.http_client import HTTPClient, HTTPExceptions, abandon_requests_if
from shinken.http_daemon import decompress

from shinken.imports import Empty
from shinken.message import Message
from shinken.worker import Worker
from shinken.load import Load
from shinken.daemon import Daemon, Interface
from shinken.log import logger
from shinken.util import get_memory, parse_memory_expr, free_memory
from shinken.stats import statsmgr
from shinken.misc.common import limit_queue


# An action that has not come back this many seconds after its timeout, while
# the queue of its worker is empty, is taken again if the scheduler asks for it
LOST_ACTION_DELAY = 300

# Seconds left to give the last results when we stop. systemd and compose wait for 60 seconds
LAST_RESULTS_TIME = 10

# Same thing for the last external commands, that the arbiter asks at each turn of its loop
LAST_COMMANDS_TIME = 5

# Same thing for the mails and the event handlers that are still running
LAST_ACTIONS_TIME = 10


# For the logs: the names and addresses of the daemons only. The links hold
# everything we got from these daemons, and the configuration holds passwords
def describe_links(links):
    return ', '.join('%s (%s)' % (link['name'], link['uri']) for link in links.values())


def describe_conf(conf):
    return ', '.join('%d %s' % (len(conf[kind]), kind) for kind in conf if kind != 'global')


# Class to tell that we are facing a non worker module
# but a standard one
class NotWorkerMod(Exception):
    pass


def load_objects(answer):
    """Decode the objects (actions, broks) sent by another daemon.

    :param bytes answer: raw HTTP answer, base64(zlib(pickle of a list))
    :raise ValueError: whatever is wrong in the answer
    """
    try:
        objects = SafeUnpickler.loads(decompress(base64.b64decode(answer)))
    except Exception as exp:  # a malformed pickle can raise nearly anything
        raise ValueError('malformed answer: %s: %s' % (type(exp).__name__, exp)) from exp
    if not isinstance(objects, list) or not all(hasattr(obj, 'my_type') for obj in objects):
        raise ValueError('malformed answer: not a list of Shinken objects')
    return objects


# Interface for Arbiter, our big MASTER
# It gives us our conf
class IForArbiter(Interface):

    # Broks of the arbiter that wait in a broker
    MAX_ARBITER_BROKS = 50000

    doc = 'Remove a scheduler connection (internal)'
    # Arbiter ask us to do not manage a scheduler_id anymore
    # I do it and don't ask why
    def remove_from_conf(self, sched_id):
        try:
            # The id comes from the URL, so it is a text
            self.app.forget_scheduler(int(sched_id))
        except (KeyError, ValueError):
            logger.warning("The arbiter asked me to remove the unknown scheduler %r", sched_id)
    remove_from_conf.doc = doc


    doc = 'Return the managed configuration ids (internal)'
    # Arbiter ask me which sched_id I manage, If it is not ok with it
    # It will ask me to remove one or more sched_id
    def what_i_managed(self):
        logger.debug("The arbiter asked me what I manage. It's %s", self.app.what_i_managed())
        return self.app.what_i_managed()
    what_i_managed.need_lock = False
    what_i_managed.doc = doc

    doc = 'Ask the daemon to drop its configuration and wait for a new one'
    # Call by arbiter if it thinks we are running but we must do not (like
    # if I was a spare that take a conf but the master returns, I must die
    # and wait a new conf)
    # Us: No please...
    # Arbiter: I don't care, hasta la vista baby!
    # Us: ... <- Nothing! We are dead! you don't get it or what??
    # Reading code is not a job for eyes only...
    def wait_new_conf(self):
        logger.debug("Arbiter wants me to wait for a new configuration")
        for sched_id in list(self.app.schedulers):
            self.app.forget_scheduler(sched_id)
        self.app.cur_conf = None
    wait_new_conf.doc = doc


    doc = 'Push broks objects to the daemon (internal)'
    # NB: following methods are only used by broker
    # Used by the Arbiter to push broks to broker
    def push_broks(self, broks):
        with self.app.arbiter_broks_lock:
            self.app.arbiter_broks.extend(broks)
            # A broker without configuration does not read them
            limit_queue(self.app.arbiter_broks, self.MAX_ARBITER_BROKS, 'broks of the arbiter')
    push_broks.method = 'post'
    # We are using a Lock just for NOT lock this call from the arbiter :)
    push_broks.need_lock = False
    push_broks.doc = doc

    doc = 'Get the external commands from the daemon (internal)'
    # The arbiter ask us our external commands in queue
    # Same than push_broks, we will not using Global lock here,
    # and only lock for external_commands
    def get_external_commands(self):
        with self.app.external_commands_lock:
            cmds = self.app.get_external_commands()
            raw = pickle.dumps(cmds)
        return raw
    get_external_commands.need_lock = False
    get_external_commands.doc = doc


    doc = 'Does the daemon got configuration (receiver)'
    # NB: only useful for receiver
    def got_conf(self):
        return self.app.cur_conf is not None or self.app.new_conf is not None
    got_conf.need_lock = False
    got_conf.doc = doc


    doc = 'Push hostname/scheduler links (receiver in direct routing)'
    # Use by the receivers to got the host names managed by the schedulers
    def push_host_names(self, sched_id, hnames):
        self.app.push_host_names(sched_id, hnames)
    push_host_names.method = 'post'
    push_host_names.doc = doc


class ISchedulers(Interface):
    """Interface for Schedulers
    If we are passive, they connect to this and send/get actions

    """

    doc = 'Push new actions to the scheduler (internal)'
    # A Scheduler send me actions to do
    def push_actions(self, actions, sched_id, push_flavor=None):
        # The scheduler keeps them, to give them later or to someone else. We do not know it
        # when we have just started: the arbiter did not send us the configuration yet, or
        # the first worker does not exist
        if self.app.interrupted or not self.app.is_my_scheduler(sched_id, push_flavor):
            raise bottle.HTTPError(503, 'I am stopping, or I do not know this scheduler')
        if not all(self.app.q_by_mod.get(getattr(a, 'module_type', 'fork')) for a in actions):
            raise bottle.HTTPError(503, 'I have no worker for these actions')
        self.app.add_actions(actions, int(sched_id))
    push_actions.method = 'post'
    push_actions.doc = doc

    doc = 'Get the returns of the actions (internal)'
    # A scheduler ask us the action return value
    def get_returns(self, sched_id, push_flavor=None):
        # print "A scheduler ask me the returns", sched_id
        ret = []
        if self.app.is_my_scheduler(sched_id, push_flavor):
            ret = self.app.get_return_for_passive(int(sched_id))
        # print "Send mack", len(ret), "returns"
        return pickle.dumps(ret)
    get_returns.encode = 'raw'
    get_returns.doc = doc


class IBroks(Interface):
    """Interface for Brokers
    They connect here and get all broks (data for brokers)
    data must be ORDERED! (initial status BEFORE update...)

    """

    doc = 'Get broks from the daemon'
    # poller or reactionner ask us actions
    def get_broks(self, bname, broks_batch=0):
        res = self.app.get_broks(broks_batch)
        return base64.b64encode(zlib.compress(pickle.dumps(res), 2))
    get_broks.encode = 'raw'
    get_broks.doc = doc


class IStats(Interface):
    """
    Interface for various stats about poller/reactionner activity
    """

    doc = 'Get raw stats from the daemon'
    def get_raw_stats(self):
        app = self.app
        res = {}

        for sched_id in app.schedulers:
            sched = app.schedulers[sched_id]
            lst = []
            res[sched_id] = lst
            for mod in app.q_by_mod:
                # In workers we've got actions send to queue - queue size
                for (i, q) in app.q_by_mod[mod].items():
                    lst.append({
                        'scheduler_name': sched['name'],
                        'module': mod,
                        'queue_number': i,
                        'queue_size': q.qsize(),
                        'return_queue_len': app.get_returns_queue_len()})
        return res
    get_raw_stats.doc = doc




class BaseSatellite(Daemon):
    """Please Add a Docstring to describe the class here"""

    def __init__(self, name, config_file, is_daemon, do_replace, debug, debug_file):
        super(BaseSatellite, self).__init__(name, config_file, is_daemon,
                                            do_replace, debug, debug_file)

        # Ours schedulers
        self.schedulers = {}

        # Now we create the interfaces
        self.interface = IForArbiter(self)
        self.istats = IStats(self)

        # Can have a queue of external_commands given by modules
        # will be taken by arbiter to process
        self.external_commands = []
        self.external_commands_lock = threading.RLock()


    # The arbiter takes a configuration away from us
    def forget_scheduler(self, sched_id):
        del self.schedulers[sched_id]


    # The arbiter can resent us new conf in the pyro_daemon port.
    # We do not want to loose time about it, so it's not a blocking
    # wait, timeout = 0s
    # If it send us a new conf, we reinit the connections of all schedulers
    def watch_for_new_conf(self, timeout):
        self.handleRequests(timeout)


    def do_stop(self):
        if self.http_daemon and self.interface:
            logger.info("[%s] Stopping all network connections", self.name)
            self.http_daemon.unregister(self.interface)
        super(BaseSatellite, self).do_stop()


    # Give the arbiter the data about what I manage
    # for me it's the ids of my schedulers
    def what_i_managed(self):
        r = {}
        new_conf = self.new_conf
        # Called without the global lock, so the main thread can add or remove
        # a scheduler during the loop
        for (k, v) in list(self.schedulers.items()):
            r[k] = v['push_flavor']
        # I have it, I will use it in a moment: it must not be sent to someone else
        if new_conf is not None:
            for (k, v) in new_conf['schedulers'].items():
                r[k] = v['push_flavor']
        return r


    # Call by arbiter to get our external commands
    def get_external_commands(self):
        res = self.external_commands
        self.external_commands = []
        return res


    # We stop: nobody will have after us the commands that our modules have just received. The
    # modules go first, so that they do not take more of them
    def give_last_commands(self):
        if not getattr(self, 'modules_manager', None):
            return
        # They have some more time to stop well: see do_stop()
        processes = [inst.process for inst in self.modules_manager.instances
                     if inst.is_external and inst.process]
        for process in processes:
            process.terminate()
        for process in processes:
            process.join(1)
        self.get_objects_from_from_queues()
        self.end_of_requests = time.monotonic() + LAST_COMMANDS_TIME
        self.route_last_commands()
        end = time.monotonic() + LAST_COMMANDS_TIME
        while self.external_commands and time.monotonic() < end:
            time.sleep(0.05)
        if self.external_commands:
            logger.warning("%d external commands are lost: the arbiter did not take them",
                           len(self.external_commands))


    # Only the receiver has something to do: with direct_routing, it sends them by itself
    def route_last_commands(self):
        pass




class Satellite(BaseSatellite):
    """Our main APP class"""

    def __init__(self, name, config_file, is_daemon, do_replace, debug, debug_file):

        super(Satellite, self).__init__(name, config_file, is_daemon, do_replace,
                                        debug, debug_file)

        # Keep broks so they can be eaten by a broker
        self.broks = []

        self.workers = {}   # dict of active workers
        # The queues of the ones that get no new action, as max_workers was lowered. They are
        # stopped once they have given back all their actions
        self.retired_workers = {}

        # Init stats like Load for workers
        self.wait_ratio = Load(initial_value=1)

        self.brok_interface = IBroks(self)
        self.scheduler_interface = ISchedulers(self)

        # Just for having these attributes defined here. explicit > implicit ;)
        self.uri2 = None
        self.uri3 = None
        self.s = None

        self.returns_queue = None
        self.q_by_mod = {}

        # The links that the arbiter replaced or removed: see keep_running_actions
        self.previous_schedulers = []
        self.passive = False


    # Wrapper function for the true con init
    def pynag_con_init(self, id):
        _t = time.time()
        r = self.do_pynag_con_init(id)
        statsmgr.timing('con-init.scheduler', time.time() - _t, "perf")
        return r


    # Initialize or re-initialize connection with scheduler
    def do_pynag_con_init(self, id):
        sched = self.schedulers[id]

        # If sched is not active, I do not try to init
        # it is just useless
        if not sched['active']:
            return

        sname = sched['name']
        uri = sched['uri']
        running_id = sched['running_id']
        timeout = sched['timeout']
        data_timeout = sched['data_timeout']
        # We come here at each turn, about each second, as long as it is stopped: say it once
        # per minute. After a success, the next problem is said at once
        now = time.monotonic()
        is_said = now < sched.get('silent_until', 0)
        if not is_said:
            sched['silent_until'] = now + 60
        log_info, log_warning = (logger.debug,) * 2 if is_said else (logger.info, logger.warning)
        log_info("[%s] Init connection with %s at %s (%ss,%ss)",
                 self.name, sname, uri, timeout, data_timeout)

        try:
            sch_con = sched['con'] = HTTPClient(
                uri=uri, strong_ssl=sched['hard_ssl_name_check'],
                timeout=timeout, data_timeout=data_timeout)
        except HTTPExceptions as exp:
            log_warning("[%s] Scheduler %s is not initialized or has network problem: %s",
                        self.name, sname, str(exp))
            sched['con'] = None
            return

        # timeout of 3s by default (short one)
        # and get the running id
        try:
            new_run_id = sch_con.get('get_running_id')
            new_run_id = float(new_run_id)
        except (HTTPExceptions, pickle.PicklingError, KeyError) as exp:
            log_warning("[%s] Scheduler %s is not initialized or has network problem: %s",
                        self.name, sname, str(exp))
            sched['con'] = None
            return
        except (TypeError, ValueError) as exp:
            log_warning("[%s] Scheduler %s gave a malformed running id, I drop the "
                        "connection: %s", self.name, sname, exp)
            sched['con'] = None
            return

        # The schedulers have been restarted: it has a new run_id.
        # So we clear all verifs, they are obsolete now.
        if sched['running_id'] != 0 and new_run_id != running_id:
            logger.info("[%s] The running id of the scheduler %s changed, "
                        "we must clear its actions",
                        self.name, sname)
            del sched['wait_homerun'][:]
            sched['actions'].clear()
        sched['running_id'] = new_run_id
        sched['silent_until'] = 0
        logger.info("[%s] Connection OK with scheduler %s", self.name, sname)


    # Manage action returned from Workers
    # We just put them into the corresponding sched
    # and we clean unused properties like sched_id
    def manage_action_return(self, action):
        # Maybe our workers end us something else than an action
        # if so, just add this in other queues and return
        cls_type = action.__class__.my_type
        if cls_type not in ['check', 'notification', 'eventhandler']:
            self.add(action)
            return

        # Ok, it's a result. We get it, and fill verifs of the good sched_id
        sched_id = action.sched_id

        # Now we now where to put action, we do not need sched_id anymore
        del action.sched_id

        # Unset the tag of the worker_id too
        try:
            del action.worker_id
        except AttributeError:
            pass

        if self.give_to_previous_scheduler(sched_id, action):
            return

        # And we remove it from the actions of the scheduler too. If it is not
        # there nobody waits for it any more: the scheduler was restarted, or the
        # action was already given back (see check_and_del_zombie_workers). It can also be
        # another one: two schedulers started in the same second use the same ids
        actions = self.schedulers.get(sched_id, {}).get('actions', {})
        known = actions.get(action.get_id())
        if known is None or getattr(action, 'queued_at', known.queued_at) != known.queued_at:
            logger.debug("[%s] Nobody waits for the result of the action %s of the scheduler %s",
                         self.name, action.get_id(), sched_id)
            return
        del actions[action.get_id()]
        # We tag it as "return wanted", and move it in the wait return queue
        # Stop, if it is "timeout" we need this information later
        # in the scheduler
        # action.status = 'waitforhomerun'
        self.schedulers[sched_id]['wait_homerun'].append(action)


    # The arbiter takes a configuration id away from us, or gives it to another scheduler. But
    # the scheduler that we had with it may still run, with another id: after a reload we can
    # take its actions with the two ids. It must have their results: without them it waits for
    # some minutes, then the checks are run again, and the notifications sent again
    def keep_running_actions(self, sched_id, sched):
        # A passive satellite is called by the scheduler, with its new id
        if (sched.get('actions') or sched.get('wait_homerun')) and not self.passive:
            self.previous_schedulers.append((sched_id, sched))


    def forget_scheduler(self, sched_id):
        self.keep_running_actions(sched_id, self.schedulers[sched_id])
        super().forget_scheduler(sched_id)


    # Look if this result is for a link that we do not have any more
    def give_to_previous_scheduler(self, sched_id, action):
        for previous_id, sched in self.previous_schedulers:
            known = sched['actions'].get(action.get_id())
            # The scheduler that has this id now can use the same ids of actions. The
            # notifications and the event handlers come back without this date
            if previous_id == sched_id and known is not None \
                    and getattr(action, 'queued_at', known.queued_at) == known.queued_at:
                del sched['actions'][action.get_id()]
                sched['wait_homerun'].append(action)
                return True
        return False


    # Only one try: maybe we lost this scheduler because it is dead
    def give_previous_results(self):
        count = 0
        for elt in list(self.previous_schedulers):
            sched = elt[1]
            ret = sched['wait_homerun']
            if ret:
                try:
                    send_ok = sched['con'] is not None and \
                        sched['con'].post('put_results', {'results': ret})
                except HTTPExceptions as exp:
                    logger.debug("[%s] Cannot give its last results to the scheduler %s: %s",
                                 self.name, sched['name'], exp)
                    send_ok = False
                if send_ok:
                    count += len(ret)
                    sched['wait_homerun'] = []
                else:
                    logger.info("[%s] %d results are lost: the scheduler %s, that is not in our "
                                "configuration any more, does not take them",
                                self.name, len(ret) + len(sched['actions']), sched['name'])
                    sched['actions'] = {}
            if all(self.is_action_lost(a) for a in sched['actions'].values()):
                self.previous_schedulers.remove(elt)
        return count


    # We were a spare, and the arbiter gave our work back: we only finish what is running
    def finish_running_actions(self):
        while self.previous_schedulers and not self.new_conf and not self.interrupted:
            self.handleRequests(1.0)
            self.get_workers_results()
            self.give_previous_results()


    # Wrapper function for stats
    def manage_returns(self):
        _t = time.time()
        r = self.do_manage_returns()
        _type = self.__class__.my_type
        statsmgr.timing('core.%s.manage-returns' % _type, time.time() - _t,
                        'perf')
        return r


    # Return the chk to scheduler and clean them
    # REF: doc/shinken-action-queues.png (6)
    def do_manage_returns(self):
        # For all schedulers, we check for waitforhomerun
        # and we send back results
        count = self.give_previous_results()
        for sched_id in self.schedulers:
            sched = self.schedulers[sched_id]
            # If sched is not active, I do not try return
            if not sched['active']:
                continue
            # Now ret have all verifs, we can return them
            send_ok = False
            if self.results_batch > 0:
                batch = min(self.results_batch, len(sched['wait_homerun']))
            else:
                batch = len(sched['wait_homerun'])
            ret = sched['wait_homerun'][:batch]
            if not ret:
                continue
            try:
                con = sched['con']
                if con is not None:  # None = not initialized
                    send_ok = con.post('put_results', {'results': ret})
                    # Not connected or sched is gone
            except (HTTPExceptions, KeyError) as exp:
                logger.error('manage_returns exception:: %s,%s ', type(exp), str(exp))
                self.pynag_con_init(sched_id)
                continue
            except AttributeError as exp:  # the scheduler must  not be initialized
                logger.error('manage_returns exception:: %s,%s ', type(exp), str(exp))
            except Exception as exp:
                logger.error("A satellite raised an unknown exception: %s (%s)", exp, type(exp))
                raise

            # We clean ONLY if the send is OK
            if send_ok:
                count += len(ret)
                del sched['wait_homerun'][:batch]
            else:
                # The results stay here, and this one says what the problem is
                self.pynag_con_init(sched_id)
        _type = self.__class__.my_type
        statsmgr.incr('core.%s.results.out' % _type, count, 'queue')


    # We know a scheduler by the id of its configuration, but the one that was replaced by a
    # spare, or removed from the configuration of the arbiter, has the same id when it comes
    # back. The flavor tells which one the arbiter wants. Old schedulers do not send it
    def is_my_scheduler(self, sched_id, push_flavor):
        sched = self.schedulers.get(int(sched_id))
        if sched is None:
            return False
        return push_flavor is None or int(push_flavor) == sched['push_flavor']


    # Get all returning actions for a call from a
    # scheduler
    def get_return_for_passive(self, sched_id):
        # I do not know this scheduler?
        if sched_id not in self.schedulers:
            logger.debug("I do not know this scheduler: %s", sched_id)
            return []

        sched = self.schedulers[sched_id]
        logger.debug("Preparing to return %s", str(sched['wait_homerun']))

        # prepare our return
        if self.results_batch > 0:
            batch = min(self.results_batch, len(sched['wait_homerun']))
        else:
            batch = len(sched['wait_homerun'])
        ret = sched['wait_homerun'][:batch]

        # and clear our dict
        del sched['wait_homerun'][:batch]
        return ret


    # Create and launch a new worker, and put it into self.workers
    def create_and_launch_worker(self, module_name='fork'):
        # create the input queue of this worker
        try:
            q = self.manager.Queue()
        # If we got no /dev/shm on linux, we can got problem here.
        # Must raise with a good message
        except OSError as exp:
            # We look for the "Function not implemented" under Linux
            if exp.errno == 38 and os.name == 'posix':
                logger.critical("Got an exception (%s). If you are under Linux, "
                                "please check that your /dev/shm directory exists and"
                                " is read-write.", str(exp))
            raise

        # If we are in the fork module, we do not specify a target
        target = None
        if module_name == 'fork':
            target = None
        else:
            for module in self.modules_manager.instances:
                if module.properties['type'] == module_name:
                    # First, see if the module is a 'worker' one or not
                    if not module.properties.get('worker_capable', False):
                        raise NotWorkerMod
                    target = module.work
            if target is None:
                return
        # We want to give to the Worker the name of the daemon (poller or reactionner)
        cls_name = self.__class__.__name__.lower()
        w = Worker(1, q, self.returns_queue, self.processes_by_worker,
                   max_plugins_output_length=self.max_plugins_output_length,
                   target=target, loaded_into=cls_name, http_daemon=self.http_daemon)
        w.module_name = module_name
        # save this worker
        self.workers[w.id] = w

        # And save the Queue of this worker, with key = worker id
        self.q_by_mod[module_name][w.id] = q
        logger.info("[%s] Allocating new %s Worker: %s", self.name, module_name, w.id)

        # Ok, all is good. Start it!
        w.start()


    # The scheduler does not know what we did of the actions without result: it launches them
    # again after some minutes. A mail that is being sent would come late, or twice
    def finish_last_actions(self):
        end = time.monotonic() + LAST_ACTIONS_TIME
        # The schedulers of a passive reactionner come to take the results
        while any(w.is_alive() and self.has_actions(w) for w in list(self.workers.values())) or \
                self.passive and any(s['wait_homerun'] for s in list(self.schedulers.values())):
            if time.monotonic() > end:
                logger.warning("[%s] I stop without waiting for the result of some commands: "
                               "their scheduler will launch them again", self.name)
                break
            self.handleRequests(0.1)
            self.get_workers_results()


    # The ones that do_loop_turn() could not give, for example because the signal came during a
    # request. Nobody will have them after us: the schedulers would wait for some minutes
    # before they launch these checks again
    def give_last_results(self):
        if self.do_actions:
            self.finish_last_actions()
        if self.passive:
            return
        # Its own time: a frozen scheduler may have used the one of the other requests
        self.end_of_requests = time.monotonic() + LAST_RESULTS_TIME
        self.get_workers_results()
        self.give_previous_results()
        waiting = [(sched_id, sched) for sched_id, sched in self.schedulers.items()
                   if sched['active'] and sched['wait_homerun']]
        for sched_id, sched in waiting:
            if sched['con'] is None:
                self.pynag_con_init(sched_id)
        left = sum(len(sched['wait_homerun']) for _, sched in waiting)
        # In several times if there is a results_batch, but only while they are accepted
        while left:
            self.manage_returns()
            before, left = left, sum(len(sched['wait_homerun']) for _, sched in waiting)
            if left == before:
                logger.warning("[%s] %d results are lost: their scheduler does not take them",
                               self.name, left)
                break


    # The main stop of this daemon. Stop all workers
    # modules and sockets
    def do_stop(self):
        if self.schedulers or self.previous_schedulers:
            self.give_last_results()
        logger.info("[%s] Stopping all workers", self.name)
        for w in self.workers.values():
            try:
                w.terminate()
                w.join(timeout=1)
            # A already dead worker or in a worker
            except (AttributeError, AssertionError):
                pass
        # Close the server socket if it was opened
        if self.http_daemon:
            if self.brok_interface:
                self.http_daemon.unregister(self.brok_interface)
            if self.scheduler_interface:
                self.http_daemon.unregister(self.scheduler_interface)
        # And then call our master stop from satellite code
        super(Satellite, self).do_stop()


    # A simple function to add objects in self
    # like broks in self.broks, etc
    # TODO: better tag ID?
    def add(self, elt):
        cls_type = elt.__class__.my_type
        if cls_type == 'brok':
            # For brok, we TAG brok with our instance_id
            elt.instance_id = 0
            self.broks.append(elt)
            return
        elif cls_type == 'externalcommand':
            logger.debug("Enqueuing an external command '%s'", str(elt.__dict__))
            with self.external_commands_lock:
                self.external_commands.append(elt)


    # Someone ask us our broks. We send them, and clean the queue
    def get_broks(self, broks_batch=0):
        _type = self.__class__.my_type
        try:
            broks_batch = int(broks_batch)
        except (TypeError, ValueError):
            logger.error("Invalid broks_batch in get_broks, should be an "
                         "integer. Ignored.")
            broks_batch = 0
        count = len(self.broks)
        if broks_batch > 0:
            count = min(broks_batch, count)
        res = self.broks[:count]
        del self.broks[:count]
        statsmgr.incr('core.%s.broks.out' % _type, count, 'queue')
        return res


    # workers are processes, they can die in a numerous of ways
    # like:
    # *99.99%: bug in code, sorry:p
    # *0.005 %: a mix between a stupid admin (or an admin without coffee),
    # and a kill command
    # *0.005%: alien attack
    # So they need to be detected, and restart if need
    def check_and_del_zombie_workers(self):
        # Active children make a join with everyone, useful :)
        active_children()

        w_to_del = []
        for w in list(self.workers.values()):
            if w.id in self.retired_workers and w.is_alive() and not self.has_actions(w):
                logger.info("[%s] Stopping the worker %s: max_workers is lower", self.name, w.id)
                w.terminate()
                w.join(timeout=1)
                del self.workers[w.id], self.retired_workers[w.id]
                continue
            # If a worker goes down and we did not ask him, it's not
            # good: we can think that we have a worker and it's not True
            # So we del it
            if not w.is_alive():
                logger.warning("[%s] The worker %s goes down unexpectedly!", self.name, w.id)
                # Terminate immediately
                w.terminate()
                w.join(timeout=1)
                w_to_del.append(w.id)

        if not w_to_del:
            return

        # What they gave back before their death is done
        self.get_workers_results()

        # OK, now really del workers from queues
        never_taken = set()
        for id in w_to_del:
            w = self.workers.pop(id)
            q = self.retired_workers.pop(id, None) or self.q_by_mod[w.module_name].pop(id)
            # The actions still in its queue were not even read by the worker
            try:
                while True:
                    a = q.get(block=False).get_data()
                    never_taken.add((a.sched_id, a.id))
            except Empty:
                pass

        # The actions it was managing will NEVER return if we do nothing
        to_requeue = []
        for sched_id, sched in self.schedulers.items():
            for a in list(sched['actions'].values()):
                if a.worker_id not in w_to_del:
                    continue
                if (sched_id, a.id) in never_taken:
                    to_requeue.append(a)
                elif a.is_a == 'check' and not getattr(a, 'already_requeued', False):
                    # Maybe already launched, but a check can be run twice. Only
                    # twice: maybe it is what kills the workers
                    a.already_requeued = True
                    to_requeue.append(a)
                else:
                    self.report_lost_action(a)
        # We do not work any more for these ones: they give again later their checks, and what
        # was not launched
        for sched_id, sched in self.previous_schedulers:
            for a in list(sched['actions'].values()):
                if a.worker_id in w_to_del and a.is_a != 'check' \
                        and (sched_id, a.id) not in never_taken:
                    self.report_lost_action(a)

        if to_requeue:
            logger.warning("[%s] I give %d actions of the dead workers to other workers",
                           self.name, len(to_requeue))
            # Maybe there is no worker left for them
            self.adjust_worker_number_by_load()
            for a in to_requeue:
                self.assign_to_a_queue(a)


    # The worker died with this action: nobody knows if the command was run.
    # A notification must not be sent twice, nor an event handler run twice, so
    # they are not launched again: they are given back as failed. The scheduler
    # logs the failed notifications.
    def report_lost_action(self, a):
        logger.error("[%s] The worker %s died while it was running the %s %s, "
                     "I do not run it again", self.name, a.worker_id, a.is_a, a.id)
        a.check_time = time.time()
        a.abort('The worker process died while it was running this command, '
                'it may not have been executed')
        self.manage_action_return(a)



    def has_actions(self, w):
        links = list(self.schedulers.values())
        # It can still run an action of a link that we do not have any more
        links += [sched for _, sched in self.previous_schedulers]
        return any(a.worker_id == w.id for sched in links for a in list(sched['actions'].values()))


    # Here we keep max_workers workers for each module, whatever the load is. The min_workers
    # of the old configurations is accepted, but has no effect
    def adjust_worker_number_by_load(self):
        to_del = []
        logger.debug("[%s] Trying to adjust worker number."
                     " Actual number : %d, wanted for each module : %d",
                     self.name, len(self.workers), self.max_workers)

        for mod in self.q_by_mod:
            while len(self.q_by_mod[mod]) < self.max_workers:
                try:
                    self.create_and_launch_worker(module_name=mod)
                # Maybe this modules is not a true worker one.
                # if so, just delete if from q_by_mod
                except NotWorkerMod:
                    to_del.append(mod)
                    break
            # A new configuration can ask for less of them
            for id in list(self.q_by_mod[mod])[self.max_workers:]:
                self.retired_workers[id] = self.q_by_mod[mod].pop(id)

        for mod in to_del:
            logger.debug("[%s] The module %s is not a worker one, "
                         "I remove it from the worker list", self.name, mod)
            del self.q_by_mod[mod]


    # Get the Queue() from an action by looking at which module
    # it wants with a round robin way to scale the load between
    # workers
    def _got_queue_from_action(self, a):
        # get the module name, if not, take fork
        mod = getattr(a, 'module_type', 'fork')
        # Python 3 dictionary views are not subscriptable.  This collection is
        # intentionally indexed below to distribute actions round-robin.
        queues = list(self.q_by_mod[mod].items())

        # Maybe there is no more queue, it's very bad!
        if len(queues) == 0:
            return (0, None)

        # if not get a round robin index to get a queue based
        # on the action id
        rr_idx = a.id % len(queues)
        (i, q) = queues[rr_idx]

        # return the id of the worker (i), and its queue
        return (i, q)


    # Add a list of actions to our queues
    def add_actions(self, lst, sched_id):
        actions = self.schedulers[sched_id]['actions']
        # After a network problem, the results can still be waiting here
        done = set(a.id for a in self.schedulers[sched_id]['wait_homerun'])
        for a in lst:
            # First we look if we do not already have it, if so
            # do nothing, we are already working! (the scheduler gives again
            # the actions that do not come back)
            if a.id in done or a.id in actions and not self.is_action_lost(actions[a.id]):
                logger.debug("[%s] I already have the action %s of the scheduler %s",
                             self.name, a.id, sched_id)
                continue
            a.sched_id = sched_id
            a.status = 'queue'
            self.assign_to_a_queue(a)


    # Look if an action will never come back from its worker. A long queue is not
    # a loss: running the action twice would only make it longer
    def is_action_lost(self, a):
        q = self.retired_workers.get(a.worker_id) or \
            self.q_by_mod.get(getattr(a, 'module_type', 'fork'), {}).get(a.worker_id)
        if q is None:
            return True
        waiting = time.monotonic() - a.queued_at
        return waiting > a.timeout + LOST_ACTION_DELAY and q.qsize() == 0


    # Take an action and put it into one queue. If there is no worker for it we
    # forget it: the scheduler will give it again later
    def assign_to_a_queue(self, a):
        msg = Message(id=0, type='Do', data=a)
        actions = self.schedulers[a.sched_id]['actions']
        (i, q) = self._got_queue_from_action(a)
        # Tag the action as "in the worker i"
        a.worker_id = i
        if q is None:
            logger.warning("[%s] No worker for the action %s", self.name, a.id)
            actions.pop(a.id, None)
            return
        a.queued_at = time.monotonic()
        # Known until its result comes back, see manage_action_return
        actions[a.id] = a
        q.put(msg)


    # Wrapper function for the real function
    def get_new_actions(self):
        _t = time.time()
        self.do_get_new_actions()
        _type = self.__class__.my_type
        statsmgr.timing('core.%s.get-new-actions' % _type, time.time() - _t,
                        'perf')


    # We get new actions from schedulers, we create a Message and we
    # put it in the s queue (from master to slave)
    # REF: doc/shinken-action-queues.png (1)
    def do_get_new_actions(self):
        # Here are the differences between a
        # poller and a reactionner:
        # Poller will only do checks,
        # reactionner do actions (notif + event handlers)
        do_checks = self.__class__.do_checks
        do_actions = self.__class__.do_actions

        # We check for new check in each schedulers and put the result in new_checks
        count = 0
        for sched_id in self.schedulers:
            # A signal came while we were waiting for the previous one: see do_loop_turn
            if self.interrupted:
                break
            sched = self.schedulers[sched_id]
            # If sched is not active, I do not try return
            if not sched['active']:
                continue

            try:
                try:
                    con = sched['con']
                except KeyError:
                    con = None
                if con is not None:  # None = not initialized
                    # OK, go for it :)
                    # Before ask a call that can be long, do a simple ping to be sure it is alive
                    con.get('ping')
                    args = {
                        'do_checks': do_checks, 'do_actions': do_actions,
                        # The lists travel as text in the URL
                        'poller_tags': ','.join(self.poller_tags),
                        'reactionner_tags': ','.join(self.reactionner_tags),
                        'worker_name': self.name,
                        'module_types': ','.join(self.q_by_mod),
                    }
                    slots = self.get_available_slots()
                    if slots is not None:
                        args['max_actions'] = slots
                    tmp = con.get('get_checks', args, wait='long')
                    try:
                        tmp = load_objects(tmp)
                    except ValueError as exp:
                        logger.error("[%s] Cannot load the actions of the scheduler %s, I drop "
                                     "the connection: %s", self.name, sched['name'], exp)
                        sched['con'] = None
                        continue
                    logger.debug("Ask actions to %d, got %d", sched_id, len(tmp))
                    # We 'tag' them with sched_id and put into queue for workers
                    # REF: doc/shinken-action-queues.png (2)
                    self.add_actions(tmp, sched_id)
                    count += len(tmp)
                else:  # no con? make the connection
                    self.pynag_con_init(sched_id)
            # Ok, con is unknown, so we create it
            # Or maybe is the connection lost, we recreate it
            except (HTTPExceptions, KeyError) as exp:
                logger.debug('get_new_actions exception:: %s,%s ', type(exp), str(exp))
                self.pynag_con_init(sched_id)
            # scheduler must not be initialized
            # or scheduler must not have checks
            except AttributeError as exp:
                logger.debug('get_new_actions exception:: %s,%s ', type(exp), str(exp))
            # What the F**k? We do not know what happened,
            # log the error message if possible.
            except Exception as exp:
                logger.error("A satellite raised an unknown exception: %s (%s)", exp, type(exp))
                raise
        _type = self.__class__.my_type
        statsmgr.incr('core.%s.actions.in' % _type, count, 'queue')


    # Returns the maximim number of actions a satellite may accept, and ask
    # to the scheduler.
    def get_available_slots(self):
        # We limit the maximum number of actions to q_factor times the number of
        # allowed concurrent processes.
        if self.max_q_size > 0:
            slots = self.max_q_size
        elif self.q_factor > 0:
            slots = self.get_workers_count() * self.processes_by_worker
            slots *= self.q_factor
        else:
            # No limits
            return None
        actions = self.get_actions_queue_len()
        return max(0, slots - actions)


    # Returns the total number of elements contained in all the workers queues
    def get_actions_queue_len(self):
        actions = 0
        for mod in self.q_by_mod:
            for q in self.q_by_mod[mod].values():
                actions += q.qsize()
        return actions


    # Returns the number of registerred workers
    def get_workers_count(self):
        return len(self.workers)


    def is_returns_queue_empty(self):
        return self.returns_queue.empty()

    def get_returns_queue_len(self):
        # The receivers have none
        return self.returns_queue.qsize() if self.returns_queue is not None else 0


    def get_returns_queue_item(self):
        return self.returns_queue.get()


    # An arbiter ask us to wait a new conf, so we must clean
    # all the mess we did, and close modules too
    def clean_previous_run(self):
        # Clean all lists
        self.schedulers.clear()
        del self.broks[:]
        with self.external_commands_lock:
            self.external_commands = self.external_commands[:]


    def do_loop_turn(self):
        logger.debug("Loop turn")
        # Maybe the arbiter ask us to wait for a new conf
        # If true, we must restart all...
        if self.cur_conf is None:
            # Clean previous run from useless objects
            # and close modules
            self.clean_previous_run()

            self.finish_running_actions()
            self.wait_for_initial_conf()
            # we may have been interrupted or so; then
            # just return from this loop turn
            if not self.new_conf:
                return
            self.setup_new_conf()

        # Now we check if arbiter speak to us in the pyro_daemon.
        # If so, we listen to it
        # When it push a conf, we reinit connections
        # Sleep in waiting a new conf :)
        # TODO: manage the diff again.
        while self.timeout > 0 and not self.interrupted:
            # Durations are not measured with the time of the day, which can go back
            begin = time.monotonic()
            # A little at a time: a signal to stop does not put an end to the wait
            self.watch_for_new_conf(min(self.timeout, 1.0))
            if self.new_conf:
                if self.graceful_enabled and self.switch_process() is True:
                    # Child successfully spawned, we're exiting
                    return
                self.setup_new_conf()
            self.timeout -= time.monotonic() - begin

        logger.debug(" ======================== ")

        self.timeout = self.polling_interval

        # We stop, and our workers too: do not replace them, do not take actions that
        # nobody will do, but give the results that we have
        if self.interrupted:
            self.get_workers_results()
            if not self.passive:
                self.manage_returns()
            return

        # Check if zombies workers are among us :)
        # If so: KILL THEM ALL!!!
        self.check_and_del_zombie_workers()

        # But also modules
        self.check_and_del_zombie_modules()

        # Print stats for debug. Each queue length is a round trip to the manager
        # process, so do not ask for them if nobody reads them
        if logger.isEnabledFor(logging.DEBUG):
            for sched_id in self.schedulers:
                sched = self.schedulers[sched_id]
                for mod in self.q_by_mod:
                    # In workers we've got actions send to queue - queue size
                    for (i, q) in self.q_by_mod[mod].items():
                        logger.debug("[%d][%s][%s] Stats: Workers:%d (Queued:%d "
                                     "TotalReturnWait:%d)", sched_id, sched['name'], mod,
                                     i, q.qsize(), self.get_returns_queue_len())

        # Before return or get new actions, see how we manage
        # old ones: are they still in queue (s)? If True, we
        # must wait more or at least have more workers
        _type = self.__class__.my_type
        wait_ratio = self.wait_ratio.get_load()
        total_q = 0
        for mod in self.q_by_mod:
            for q in self.q_by_mod[mod].values():
                total_q += q.qsize()
        if total_q != 0 and wait_ratio < 2 * self.polling_interval:
            logger.debug("I decide to up wait ratio")
            self.wait_ratio.update_load(wait_ratio * 2)
            # self.wait_ratio.update_load(self.polling_interval)
        else:
            # Go to self.polling_interval on normal run, if wait_ratio
            # was >2*self.polling_interval,
            # it make it come near 2 because if < 2, go up :)
            self.wait_ratio.update_load(self.polling_interval)
        wait_ratio = self.wait_ratio.get_load()
        logger.debug("Wait ratio: %f", wait_ratio)
        statsmgr.gauge('core.%s.wait-ratio' % _type, wait_ratio, 'queue')

        # We can wait more than 1s if needed,
        # no more than 5s, but no less than 1
        timeout = self.timeout * wait_ratio
        timeout = max(self.polling_interval, timeout)
        self.timeout = min(5 * self.polling_interval, timeout)
        statsmgr.gauge('core.%s.timeout' % _type, self.timeout, 'queue')

        # Maybe we do not have enough workers, we check for it
        # and launch the new ones if needed
        self.adjust_worker_number_by_load()

        # Manage all messages we've got in the last timeout
        # for queue in self.return_messages:
        self.get_workers_results()

        # If we are passive, we do not initiate the check getting
        # and return
        if not self.passive:
            # Now we can get new actions from schedulers
            self.get_new_actions()

            # We send all finished checks
            # REF: doc/shinken-action-queues.png (6)
            self.manage_returns()

        # Get objects from our modules that are not worker based
        self.get_objects_from_from_queues()

        # Say to modules it's a new tick :)
        self.hook_point('tick')

        # Checks if memory consumption did not exceed allowed thresold
        self.check_memory_usage()


    def get_workers_results(self):
        while not self.is_returns_queue_empty():
            item = self.get_returns_queue_item()
            self.manage_action_return(item)


    # Do this satellite (poller or reactionner) post "daemonize" init:
    # we must register our interfaces for 3 possible callers: arbiter,
    # schedulers or brokers.
    def do_post_daemon_init(self):
        # And we register them
        self.uri2 = self.http_daemon.register(self.interface)
        self.uri3 = self.http_daemon.register(self.brok_interface)
        self.uri4 = self.http_daemon.register(self.scheduler_interface)
        self.uri5 = self.http_daemon.register(self.istats)

        # self.s = Queue() # Global Master -> Slave
        # We can open the Queue for fork AFTER
        self.q_by_mod['fork'] = {}

        self.returns_queue = self.manager.Queue()

        # For multiprocess things, we should not have
        # socket timeouts.
        import socket
        socket.setdefaulttimeout(None)


    # Setup the new received conf from arbiter
    def setup_new_conf(self):
        conf = self.new_conf
        logger.debug("[%s] Sending us a configuration: %s", self.name, describe_conf(conf))
        self.cur_conf = conf
        g_conf = conf['global']

        # Got our name from the globals
        if 'poller_name' in g_conf:
            name = g_conf['poller_name']
            service = 'poller'
        elif 'reactionner_name' in g_conf:
            name = g_conf['reactionner_name']
            service = 'reactionner'
        else:
            name = 'Unnamed satellite'
            service = 'unknown'
        self.name = name
        self.statsd_host = g_conf['statsd_host']
        self.statsd_port = g_conf['statsd_port']
        self.statsd_prefix = g_conf['statsd_prefix']
        self.statsd_enabled = g_conf['statsd_enabled']
        self.statsd_interval = g_conf['statsd_interval']
        self.statsd_types = g_conf['statsd_types']
        self.statsd_pattern = g_conf['statsd_pattern']
        self.harakiri_threshold = parse_memory_expr(g_conf['harakiri_threshold'])

        if self.harakiri_threshold is not None:
            self.raw_conf = self.new_conf
        else:
            self.raw_conf = None
        self.new_conf = None
        if self.aggressive_memory_management:
            free_memory()

        # we got a name, we can now say it to our statsmgr
        statsmgr.register(self, self.name, service,
                          statsd_host=self.statsd_host,
                          statsd_port=self.statsd_port,
                          statsd_prefix=self.statsd_prefix,
                          statsd_enabled=self.statsd_enabled,
                          statsd_interval=self.statsd_interval,
                          statsd_types=self.statsd_types,
                          statsd_pattern=self.statsd_pattern)

        self.passive = g_conf['passive']
        if self.passive:
            logger.info("[%s] Passive mode enabled.", self.name)

        # If we've got something in the schedulers, we do not want it anymore
        for sched_id in conf['schedulers']:

            already_got = False

            # We can already got this conf id, but with another address
            if sched_id in self.schedulers:
                new_addr = conf['schedulers'][sched_id]['address']
                old_addr = self.schedulers[sched_id]['address']
                new_port = conf['schedulers'][sched_id]['port']
                old_port = self.schedulers[sched_id]['port']

                # Should got all the same to be ok :)
                if new_addr == old_addr and new_port == old_port:
                    already_got = True
                else:
                    self.keep_running_actions(sched_id, self.schedulers[sched_id])

            if already_got:
                logger.info("[%s] We already got the conf %d (%s)",
                            self.name, sched_id, conf['schedulers'][sched_id]['name'])
                wait_homerun = self.schedulers[sched_id]['wait_homerun']
                actions = self.schedulers[sched_id]['actions']
                running_id = self.schedulers[sched_id]['running_id']

            s = conf['schedulers'][sched_id]
            self.schedulers[sched_id] = s

            if s['name'] in g_conf['satellitemap']:
                s.update(g_conf['satellitemap'][s['name']])
            proto = 'http'
            if s['use_ssl']:
                proto = 'https'
            uri = '%s://%s:%s/' % (proto, s['address'], s['port'])

            self.schedulers[sched_id]['uri'] = uri
            if already_got:
                self.schedulers[sched_id]['wait_homerun'] = wait_homerun
                self.schedulers[sched_id]['actions'] = actions
                # Needed to see at the next connection that it was restarted
                self.schedulers[sched_id]['running_id'] = running_id
            else:
                self.schedulers[sched_id]['wait_homerun'] = []
                self.schedulers[sched_id]['actions'] = {}
                self.schedulers[sched_id]['running_id'] = 0
            self.schedulers[sched_id]['active'] = s['active']
            self.schedulers[sched_id]['timeout'] = s['timeout']
            self.schedulers[sched_id]['data_timeout'] = s['data_timeout']
            # The one that we already have may have been restarted: we connect again at our next
            # request, but we may have to give results before
            self.schedulers[sched_id]['con'] = None

            # Do not connect if we are a passive satellite
            if not self.passive and not already_got:
                # And then we connect to it :)
                self.pynag_con_init(sched_id)

        # Now the limit part, 0 mean: number of cpu of this machine :)
        # if not available, use 4 (modern hardware)
        self.max_workers = g_conf['max_workers']
        if self.max_workers == 0:
            try:
                self.max_workers = cpu_count()
            except NotImplementedError:
                self.max_workers = 4
        logger.info("[%s] Using max workers: %s", self.name, self.max_workers)

        self.processes_by_worker = g_conf['processes_by_worker']
        self.max_q_size = g_conf['max_q_size']
        self.q_factor = g_conf['q_factor']
        self.results_batch = g_conf['results_batch']
        self.polling_interval = g_conf['polling_interval']
        self.timeout = self.polling_interval

        # Now set tags
        # ['None'] is the default tags
        self.poller_tags = g_conf.get('poller_tags', ['None'])
        self.reactionner_tags = g_conf.get('reactionner_tags', ['None'])
        self.max_plugins_output_length = g_conf.get('max_plugins_output_length', 8192)

        # Set our giving timezone from arbiter
        use_timezone = g_conf['use_timezone']
        if use_timezone != 'NOTSET':
            logger.info("[%s] Setting our timezone to %s", self.name, use_timezone)
            os.environ['TZ'] = use_timezone
            time.tzset()

        logger.info("We have our schedulers: %s", describe_links(self.schedulers))

        # Now manage modules
        # TODO: check how to better handle this with modules_manager..
        mods = g_conf['modules']
        for module in mods:
            # If we already got it, bypass
            if module.module_type not in self.q_by_mod:
                logger.debug("Add module object %s", str(module))
                self.modules_manager.modules.append(module)
                logger.info("[%s] Got module: %s ", self.name, module.module_type)
                self.q_by_mod[module.module_type] = {}

        # The running workers only know the values of their start. The ones of the modules have
        # their own code
        for w in list(self.workers.values()):
            if w.module_name == 'fork':
                w.send_message(Message(id=0, type='Settings', data={
                    'processes_by_worker': self.processes_by_worker,
                    'max_plugins_output_length': self.max_plugins_output_length,
                    'timezone': None if use_timezone == 'NOTSET' else use_timezone}))


    # Gets internal metrics for both statsd and
    def get_internal_metrics(self):
        _type = self.__class__.my_type

        # Queues
        metrics = [
            ('core.%s.mem' % _type, get_memory(), 'system'),
            ('core.%s.workers' % _type, len(self.workers), 'system'),
            ('core.%s.external-commands.queue' % _type,
             len(self.external_commands), 'queue'),
            ('core.%s.broks.queue' % _type, len(self.broks), 'queue'),
            ('core.%s.results.queue' % _type, self.get_returns_queue_len(),
             'queue'),
        ]

        actions = self.get_actions_queue_len()
        metrics.append(('core.%s.actions.queue' % _type, actions, 'queue'))
        return metrics


    # Main structure for stats, given over HTTP
    def get_stats_struct(self):
        now = int(time.time())
        # call the daemon one
        res = super(Satellite, self).get_stats_struct()
        _type = self.__class__.my_type
        res.update({'name': self.name, 'type': _type})
        # The receiver do nto have a passie prop
        if hasattr(self, 'passive'):
            res['passive'] = self.passive
        # metrics specific
        metrics = res['metrics']
        for metric in self.get_internal_metrics():
            name, value, mtype = metric
            metrics.append((name, value, now, mtype))
        return res


    def main(self):
        try:
            for line in self.get_header():
                logger.info(line)

            self.load_config_file()

            self.init_log_level(self.log_level)

            # Look if we are enabled or not. If ok, start the daemon mode
            self.look_for_early_exit()
            self.load_parent_config()
            self.do_daemon_init_and_start()
            abandon_requests_if(self.must_abandon_requests)

            self.do_post_daemon_init()

            self.load_modules_manager()

            # We wait for initial conf
            self.wait_for_initial_conf()
            if not self.new_conf:  # we must have either big problem or was requested to shutdown
                self.request_stop()
            self.setup_new_conf()

            # We can load our modules now
            self.modules_manager.set_modules(self.modules_manager.modules)
            self.do_load_modules()
            # And even start external ones
            self.modules_manager.start_external_instances()

            # Allocate Mortal Threads
            for _ in range(1, self.max_workers):
                to_del = []
                for mod in self.q_by_mod:
                    try:
                        self.create_and_launch_worker(module_name=mod)
                    # Maybe this modules is not a true worker one.
                    # if so, just delete if from q_by_mod
                    except NotWorkerMod:
                        to_del.append(mod)

                for mod in to_del:
                    logger.debug("The module %s is not a worker one, "
                                 "I remove it from the worker list", mod)
                    del self.q_by_mod[mod]

            # Now main loop
            self.do_mainloop()
        except Exception:
            self.print_unrecoverable(traceback.format_exc())
            raise
