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

from shinken.imports import Empty

from multiprocessing import Process, Queue
import os
import time
import sys
import signal
import traceback


from shinken.log import logger
from shinken.misc.common import RateLimiter, setproctitle
from shinken.util import leave_parent_daemon, parent_is_gone

# Seconds without being able to launch any command, for lack of descriptors, of processes or
# of memory, before the worker gives up and lets another one take its place
MAX_SHORTAGE = 30

_shortages = RateLimiter()


class Worker(object):
    """This class is used for poller and reactionner to work.
    The worker is a process launch by theses process and read Message in a Queue
    (self.s) (slave)
    They launch the Check and then send the result in the Queue self.m (master)
    they can die if they do not do anything (param timeout)

    """

    id = 0  # None
    _process = None
    _mortal = None
    _idletime = None
    _timeout = None
    _c = None

    def __init__(self, id, s, returns_queue, processes_by_worker, mortal=True, timeout=300,
                 max_plugins_output_length=8192, target=None, loaded_into='unknown',
                 http_daemon=None):
        self.id = self.__class__.id
        self.__class__.id += 1

        self._mortal = mortal
        self._idletime = 0
        self._timeout = timeout
        self.s = None
        self.processes_by_worker = processes_by_worker
        self._c = Queue()  # Private Control queue for the Worker
        # By default, take our own code
        if target is None:
            target = self.work
        self._process = Process(target=self._prework, args=(target, s, returns_queue, self._c))
        self.returns_queue = returns_queue
        self.max_plugins_output_length = max_plugins_output_length
        self.i_am_dying = False
        # When it became impossible to launch the commands, and the last try
        self.shortage_start = self.last_try = None
        # pid of the daemon owning this worker: the worker must not outlive it
        self._parent_pid = os.getpid()
        # Keep a trace where the worker is launch from (poller or reactionner?)
        self.loaded_into = loaded_into
        if os.name != 'nt':
            self.http_daemon = http_daemon
        else:  # windows forker do not like pickle http/lock
            self.http_daemon = None

    def _prework(self, real_work, *args):
        """Prepare the forked worker process, then run ``real_work``.

        The worker dies with its parent daemon and closes its copy of the
        daemon listening socket, so that a daemon killed with SIGKILL can be
        restarted on the same port.
        """
        leave_parent_daemon(self._parent_pid, self.http_daemon)
        real_work(*args)

    def is_mortal(self):
        return self._mortal


    def start(self):
        self._process.start()


    # Kill the background process
    # AND close correctly the queues (input and output)
    # each queue got a thread, so close it too....
    def terminate(self):
        self._process.terminate()
        # Is we are with a Manager() way
        # there should be not such functions
        if hasattr(self._c, 'close'):
            self._c.close()
            self._c.join_thread()
        if hasattr(self.s, 'close'):
            self.s.close()
            self.s.join_thread()

    def join(self, timeout=None):
        self._process.join(timeout)

    def is_alive(self):
        return self._process.is_alive()

    def is_killable(self):
        return self._mortal and self._idletime > self._timeout

    def add_idletime(self, time):
        self._idletime = self._idletime + time

    def reset_idle(self):
        self._idletime = 0

    def send_message(self, msg):
        self._c.put(msg)

    # A zombie is immortal, so kill not be kill anymore
    def set_zombie(self):
        self._mortal = False

    # Get new checks if less than nb_checks_max
    # If no new checks got and no check in queue,
    # sleep for 1 sec
    # REF: doc/shinken-action-queues.png (3)
    def get_new_checks(self):
        try:
            while(len(self.checks) < self.processes_by_worker):
                # print "I", self.id, "wait for a message"
                msg = self.s.get(block=False)
                if msg is not None:
                    self.checks.append(msg.get_data())
                # print "I", self.id, "I've got a message!"
        except Empty:
            if len(self.checks) == 0:
                self._idletime = self._idletime + 1
                time.sleep(1)
        # Maybe the Queue() is not available, if so, just return
        # get back to work :)
        except IOError:
            return


    # One action that fails in an unexpected way must not take down the worker
    # and all the other actions it is running
    def abort_action(self, action, exp):
        logger.error("[%d] The action %s raised an exception, I drop it: %s",
                     self.id, action.id, traceback.format_exc())
        action.abort('Internal error: %s' % exp)


    # Launch checks that are in status
    # REF: doc/shinken-action-queues.png (4)
    def launch_new_checks(self):
        # queue
        now = time.monotonic()
        if self.shortage_start is not None and now - self.last_try < 1:
            return
        for chk in self.checks:
            if chk.status == 'queue':
                self._idletime = 0
                try:
                    r = chk.execute()
                except Exception as exp:
                    self.abort_action(chk, exp)
                    continue
                if r != 'shortage':
                    self.shortage_start = None
                    continue
                if self.shortage_start is None:
                    self.shortage_start = now
                self.last_try = now
                if now - self.shortage_start < MAX_SHORTAGE:
                    # It is not the fault of this action, nor a result: it can wait for the
                    # end of the running ones
                    if _shortages.allows('warning'):
                        logger.warning("[%d] I cannot launch more commands now, I will try "
                                       "again: %s", self.id, chk.output)
                    chk.status = 'queue'
                    return
                # Maybe a leak of ours. We die as soon as we have returned all the actions
                if not self.i_am_dying:
                    logger.error("[%d] I could not launch any command for %d seconds, I give my "
                                 "place to another worker: %s, action %s", self.id, MAX_SHORTAGE,
                                 chk.output, chk.id)
                self.i_am_dying = True


    # Check the status of checks
    # if done, return message finished :)
    # REF: doc/shinken-action-queues.png (5)
    def manage_finished_checks(self):
        to_del = []
        wait_time = 1
        now = time.monotonic()
        for action in self.checks:
            if action.status == 'launched' and action.last_poll < now - action.wait_time:
                try:
                    action.check_finished(self.max_plugins_output_length)
                except Exception as exp:
                    self.abort_action(action, exp)
                wait_time = min(wait_time, action.wait_time)
                # If action done, we can launch a new one
            if action.status in ('done', 'timeout'):
                to_del.append(action)
                # We answer to the master
                # msg = Message(id=self.id, type='Result', data=action)
                try:
                    self.returns_queue.put(action)
                except IOError as exp:
                    logger.error("[%d] Exiting: %s", self.id, exp)
                    sys.exit(2)

        # Little sleep
        self.wait_time = wait_time

        for chk in to_del:
            self.checks.remove(chk)

        # Little sleep
        time.sleep(wait_time)

    # Wrapper function for work in order to catch the exception
    # to see the real work, look at do_work
    def work(self, s, returns_queue, c):
        try:
            self.do_work(s, returns_queue, c)
        # Catch any exception, try to print it and exit anyway
        except Exception as exp:
            logger.error("Worker '%d' exit with an unmanaged exception : %s",
                         self.id, traceback.format_exc())
            # Ok I die now
            raise


    # id = id of the worker
    # s = Global Queue Master->Slave
    # m = Queue Slave->Master
    # return_queue = queue managed by manager
    # c = Control Queue for the worker
    def do_work(self, s, returns_queue, c):
        # restore default signal handler for the workers:
        signal.signal(signal.SIGTERM, signal.SIG_DFL)

        self.set_proctitle()

        if self.http_daemon:
            # The worker is forked after the Cheroot server has started its
            # thread pool.  Stopping that copied server in the child can wait
            # forever for threads which only exist in the parent process.
            # Workers are terminated with their owning satellite, so discard
            # the inherited Python object without touching the parent's
            # running server.
            self.http_daemon = None

        self.checks = []
        self.returns_queue = returns_queue
        self.s = s
        while True:
            # If we are dying (big problem!) we do not
            # take new jobs, we just finished the current one
            if not self.i_am_dying:
                # REF: doc/shinken-action-queues.png (3)
                if self.shortage_start is None:
                    self.get_new_checks()
                # REF: doc/shinken-action-queues.png (4)
                self.launch_new_checks()
            # REF: doc/shinken-action-queues.png (5)
            self.manage_finished_checks()

            # Now get order from master
            try:
                cmsg = c.get(block=False)
                if cmsg.get_type() == 'Die':
                    logger.debug("[%d] Dad say we are dying...", self.id)
                    break
                if cmsg.get_type() == 'Settings':
                    self.change_settings(**cmsg.get_data())
            except Exception:
                pass

            # Look if we are dying, and if we finish all current checks
            # if so, we really die, our master poller will launch a new
            # worker because we were too weak to manage our job :(
            if len(self.checks) == 0 and self.i_am_dying:
                logger.warning("[%d] I DIE because I cannot do my job as I should"
                               "(too many open files?)... forgot me please.", self.id)
                break

            # Our daemon was killed (no 'Die' message could be sent): exit
            # instead of becoming an orphan
            if parent_is_gone(self._parent_pid):
                logger.warning("[%d] My parent daemon is gone, I exit", self.id)
                break

    # A new configuration does not start us again
    def change_settings(self, processes_by_worker, max_plugins_output_length, timezone):
        self.processes_by_worker = processes_by_worker
        self.max_plugins_output_length = max_plugins_output_length
        if timezone is not None:
            # For the plugins
            os.environ['TZ'] = timezone
            time.tzset()

    def set_proctitle(self):
        setproctitle("shinken-%s worker" % self.loaded_into)
