"""An arbiter configuration and fake daemons that answer it, for the high availability tests.

Only the HTTP client is replaced: the links, the dispatcher and the arbiter are the real ones.
"""

import itertools
import pickle
import time
from unittest import mock

from conf_from_text import ConfFromText
from shinken_test import time_hacker

from shinken.dispatcher import Dispatcher
from shinken.http_client import HTTPException, HTTPNobodyThere, HTTPSecretRefused
from shinken.safepickle import SafeUnpickler

TIMEOUT = HTTPException('Operation timed out after 3000 milliseconds')
REFUSED = HTTPNobodyThere('Connection refused')

HOSTS = ''.join("define host{\n use gen-host\n host_name host-%d\n contacts admin\n}\n" % i
                for i in range(4))

CONTACT = "define contact{\n contact_name admin\n notificationways nw\n}\n"


def daemon(kind, name, port, **properties):
    lines = ['%s_name %s' % (kind, name), 'address %s' % name, 'port %d' % port]
    lines.extend('%s %s' % item for item in properties.items())
    return 'define %s{\n %s\n}\n' % (kind, '\n '.join(lines))


ARBITERS = (daemon('arbiter', 'arbiter-master', 7770, host_name='master.example.com')
            + daemon('arbiter', 'arbiter-spare', 7770, host_name='spare.example.com', spare=1))
SCHEDULERS = (daemon('scheduler', 'scheduler-master', 7768)
              + daemon('scheduler', 'scheduler-spare', 7768, spare=1))
SATELLITES = (daemon('poller', 'poller-1', 7771) + daemon('reactionner', 'reactionner-1', 7769)
              + daemon('broker', 'broker-1', 7772, manage_arbiters=1))


class FakeDaemon:
    """What answers at an address, with the configurations that it manages."""

    # All the requests, to all the daemons: name of the daemon, path
    journal = []

    def __init__(self, name):
        self.name = name
        self.calls = []
        # The exception that each request gets, None when the daemon answers
        self.error = None
        # It was started with another shared secret
        self.refuses_secret = False
        # Path of a request -> its answer, or the exception to raise
        self.answers = {}
        # Configuration id -> push flavor
        self.managed = {}
        self.got_conf = False
        self.confs = []
        # The external commands that a scheduler got
        self.commands = []
        # A scheduler that has to give its configuration back saves its retention
        # first: number of requests before the end
        self.release_time = 0
        self.releasing = 0

    def answer(self, path, args):
        self.calls.append(path)
        self.journal.append((self.name, path))
        answer = self.error or self.answers.get(path)
        if answer is TIMEOUT:
            time_hacker.time_warp(3)
        if isinstance(answer, Exception):
            raise answer
        if self.refuses_secret and path != 'ping':
            raise HTTPSecretRefused('401, it refuses our shared secret')
        if answer is not None:
            return answer
        if path == 'ping':
            return 'pong'
        if path == 'what_i_managed':
            if self.releasing:
                self.releasing -= 1
                if not self.releasing:
                    self.managed = {}
            # JSON only has texts for the keys
            return {str(cfg_id): flavor for cfg_id, flavor in self.managed.items()}
        if path in ('have_conf', 'got_conf'):
            return self.got_conf
        if path == 'put_conf':
            conf = args['conf']
            self.confs.append(conf)
            self.got_conf = True
            if isinstance(conf, bytes):  # the whole configuration, for a spare arbiter
                pass
            elif 'instance_name' in conf:  # a scheduler has only one
                self.managed = {conf['instance_id']: conf['push_flavor']}
            else:
                self.managed.update({cfg_id: sched['push_flavor']
                                     for cfg_id, sched in conf['schedulers'].items()})
        elif path == 'remove_from_conf':
            del self.managed[args['sched_id']]
        elif path == 'scheduler_is_down':
            self.managed[args['sched_id']] = 0
        elif path == 'wait_new_conf':
            self.got_conf = False
            self.releasing = self.release_time
            if not self.releasing:
                self.managed = {}
        elif path == 'remove_from_conf':
            self.managed.pop(args['sched_id'], None)
        elif path == 'run_external_commands':
            self.commands.extend(args['cmds'])
        elif path == 'get_external_commands':
            return pickle.dumps([])
        return None

    def get(self, path, args={}, wait='short'):
        return self.answer(path, args)

    def post(self, path, args, wait='short'):
        return self.answer(path, args)

    def count(self, path):
        return self.calls.count(path)


class FakeSatellitesTest(ConfFromText):
    """The master arbiter, in front of daemons that the tests stop and start."""

    objects = HOSTS + CONTACT + ARBITERS + SCHEDULERS + SATELLITES

    def setUp(self):
        self.load(self.objects)
        self.assert_correct()
        self.daemons = {}

        patcher = mock.patch('shinken.objects.satellitelink.HTTPClient',
                             side_effect=lambda **options: self.connect(**options))
        patcher.start()
        self.addCleanup(patcher.stop)
        patcher = mock.patch('time.monotonic', lambda: time.time())
        patcher.start()
        self.addCleanup(patcher.stop)
        # The seconds that a busy machine loses are not simulated ones. A date still comes after
        # the previous one
        start, readings = time_hacker.my_oldtime(), itertools.count()
        patcher = mock.patch.object(time_hacker, 'my_oldtime',
                                    lambda: start + next(readings) / 10 ** 6)
        patcher.start()
        self.addCleanup(patcher.stop)

        self.arbiter_conf = self.dispatcher.conf
        self.dispatcher = Dispatcher(self.arbiter_conf, self.link('arbiter-master'))
        FakeDaemon.journal.clear()
        for link in self.links():
            self.daemons[link.address] = FakeDaemon(link.address)

    def connect(self, address, **options):
        """A new connection"""
        con = self.daemons.setdefault(address, FakeDaemon(address))
        con.uri = 'http://%s/' % address
        return con

    def start_arbiter(self, name):
        """This arbiter leads. It does not know what happened before"""
        pack = self.arbiter_conf.whole_conf_pack
        self.arbiter_conf = SafeUnpickler.loads(pack)
        self.arbiter_conf.whole_conf_pack = pack
        self.dispatcher = Dispatcher(self.arbiter_conf, self.link(name))

    def reload(self, objects, arbiter='arbiter-master'):
        """The administrator changed the configuration, then restarted the arbiter. The daemons
        that are new in it are started too"""
        self.load(objects)
        self.assert_correct()
        self.arbiter_conf = self.dispatcher.conf
        self.dispatcher = Dispatcher(self.arbiter_conf, self.link(arbiter))
        for link in self.links():
            self.daemons.setdefault(link.address, FakeDaemon(link.address))

    def links(self):
        conf = self.arbiter_conf
        return [link for links in (conf.arbiters, conf.schedulers, conf.pollers,
                                   conf.reactionners, conf.brokers, conf.receivers)
                for link in links]

    def link(self, name):
        return next(link for link in self.links() if link.get_name() == name)

    def kill(self, name):
        """The process of the daemon dies: its port is closed"""
        self.daemons[name].error = REFUSED
        self.daemons[name].managed = {}
        self.daemons[name].got_conf = False

    def start(self, name):
        self.daemons[name].error = None

    def turn(self):
        """What the main loop of the arbiter does each second"""
        self.dispatcher.check_alive()
        self.dispatcher.check_dispatch()
        self.dispatcher.dispatch()
        self.dispatcher.push_host_names()
        self.dispatcher.check_bad_dispatch()

    def tick(self, seconds=1):
        """Run the main loop. Return the seconds lost by its longest turn"""
        end = time.time() + seconds
        longest = 0
        while time.time() < end:
            time_hacker.time_warp(1)
            start = time.time()
            self.turn()
            longest = max(longest, time.time() - start)
        return round(longest)

    def tick_until(self, condition, seconds):
        """Return the number of seconds before the condition is true"""
        start = time.time()
        while time.time() < start + seconds:
            self.tick()
            if condition():
                return time.time() - start
        self.fail('not done after %d seconds' % seconds)

    def manager(self):
        """The name of the scheduler that has the configuration, for the arbiter"""
        sched = self.arbiter_conf.confs[0].assigned_to
        return sched and sched.get_name()
