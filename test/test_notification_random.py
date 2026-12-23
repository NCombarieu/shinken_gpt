"""Random lives of hosts and services, with a judge that looks at what the contacts receive.

The rules of the judge are the ones of doc/admin/17-notifications.md, written another way than in
the scheduler: it only looks at the states, minute by minute. The seeds are fixed, so a failure
can be played again. After a change in the notifications, use other SEEDS for a while: 300 lives
take about 10 minutes.
"""

import random
import time
from collections import defaultdict

from shinken_test import unittest
from test_notification_rules import CRITICAL, DOWN, OK, WARNING, NotificationTest

# Each of them fails when one of the rules is removed from the scheduler: wait for the next
# check, look at the blocks regularly, delay from the start of the problem...
SEEDS = (7, 23, 28, 34, 40, 74)
# In these ones, a host also loses a ping from time to time
SEEDS_WITH_LOSSES = (8, 9, 13)
STEP = 2  # minutes
HOURS = 30  # with a night
# A try each 5 minutes, and the loops of the scheduler
MARGIN = 5 + 3 * STEP
WAIT = 30  # See NOTIFICATION_WAIT_RESULT

HOST = """
define host{
    use                     a-host
    host_name               %s
    contacts                %s
    notification_period     %s
    max_check_attempts      %d
    check_interval          %d
    notification_interval   %d
    first_notification_delay %d
    notification_options    %s
    %s
}
"""
SERVICE = """
define service{
    use                     a-service
    service_description     %s
    host_name               %s
    contacts                %s
    notification_period     %s
    max_check_attempts      %d
    check_interval          %d
    notification_interval   %d
    first_notification_delay %d
    flap_detection_enabled  %d
    is_volatile             %d
    %s
}
"""
PASSIVE = 'active_checks_enabled 0\n passive_checks_enabled 1\n'
CONTACTS = ('admin', 'day-worker', 'admin,day-worker')
INTERVALS = (0, 0, 10, 60, 1440)


class Judge:
    """What an item was, and what its contacts know about it"""

    def __init__(self, test, name):
        self.test = test
        self.name = name
        self.state = 'PENDING'
        self.problem = False
        self.last_ok_at = 0
        self.changed_at = 0  # last change of HARD state, that must be told
        self.other_state_at = 0  # last change of HARD state, that can be told
        self.result_at = -1  # last result of a check
        self.last_chk = 0
        self.blocked_at = -1  # by something else than the periods
        self.checks_changed_at = -1000  # a check was planned, or not any more
        self.downtime_ended_at = -1
        self.in_downtime = False
        self.told = {}  # contact -> minute of the last message
        self.told_at = -1
        self.free_since = None
        self.blocked_minutes = []
        self.silent_minutes = []  # nobody was told, but it was possible

    @property
    def item(self):
        """Another one after each restart"""
        host, _, service = self.name.partition('/')
        return self.test.service(service, host) if service else self.test.host(host)

    def fail(self, message, *args):
        self.test.fail('seed %d, minute %d, %s: %s\n%s' % (
            self.test.seed, self.test.minute, self.name, message % args,
            '\n'.join(self.get_story()[-60:])))

    def get_story(self):
        """What happened to this item, to its host and to all of them"""
        names = self.name.split('/')
        return [line for line in self.test.story
                if any(name in line for name in names) or
                not any(name in line for name in self.test.short_names)]

    def is_blocked(self, item):
        host = getattr(item, 'host', None)
        masters = [host] if host else []
        if self.name == 'srv/slave':
            masters.append(self.test.service('master'))
        elif not host and 'u' not in item.notification_options:
            masters += [item, *item.parents] if item.state == 'UNREACHABLE' else item.parents
        return not item.enable_notifications or not item.notifications_enabled or \
            item.scheduled_downtime_depth > 0 or item.problem_has_been_acknowledged or \
            item.is_flapping or bool(host and host.scheduled_downtime_depth) or \
            any(master.state not in ('UP', 'OK', 'PENDING') for master in masters)

    def is_free(self, item):
        """At least one contact can receive a problem now"""
        return item.notification_period.is_time_valid(time.time()) and any(
            self.test.can_receive(contact.get_name()) for contact in item.contacts)

    def get_wait(self, item):
        """How long a problem that was blocked can wait, in minutes"""
        if not item.active_checks_enabled:
            if self.test.poller_lost_at is not None and item.get_checks_in_progress():
                return 2 * WAIT  # A service that depends on this one asked for a check
            return min(WAIT, item.notification_interval or WAIT)
        return item.check_interval + (WAIT if self.test.poller_lost_at is not None else 0)

    def get_free_minutes(self, item):
        """How long nothing blocked the message since it is due, whatever the periods are.

        The time without any block that goes on at this moment counts from its start. A block can
        start and end between two looks: one more step for each of them.
        """
        due_at = self.changed_at
        if self.told_at >= max(due_at, self.downtime_ended_at) and \
                not getattr(item, 'is_volatile', False):
            due_at = self.told_at + item.notification_interval
        start = max([minute for minute in self.blocked_minutes if minute < due_at], default=0)
        blocked = [minute for minute in self.blocked_minutes if minute > start]
        blocks = [minute for minute in blocked if minute - STEP not in blocked]
        return self.test.minute - start - STEP * (len(blocked) - len(blocks))

    def look_before(self):
        """Before the scheduler works"""
        self.blocked_before = self.is_blocked(self.item)

    def look(self, messages):
        """After one step of the scheduler

        :param list messages: the (contact, message) of this step
        """
        test, item, now = self.test, self.item, self.test.minute
        if item.last_chk != self.last_chk:
            self.last_chk, self.result_at = item.last_chk, now
        problem = item.state not in ('OK', 'UP', 'PENDING') and item.state_type == 'HARD'
        old_problem, old_state = self.problem, self.state
        if problem and (not self.problem or item.state != self.state):
            self.other_state_at = now
            # DOWN or UNREACHABLE: it can be told again, but there is no need to
            if not self.problem or item.my_type == 'service':
                self.changed_at = now
        if item.state in ('OK', 'UP', 'PENDING'):
            self.last_ok_at = now
        self.problem, self.state = problem, item.state
        in_downtime = item.scheduled_downtime_depth > 0
        if self.in_downtime and not in_downtime:
            self.downtime_ended_at = now
        self.in_downtime = in_downtime

        blocked = self.is_blocked(item)
        self.free_minutes = self.get_free_minutes(item)
        for contact, message in messages:
            if message in ('OK', 'UP'):
                self.judge_recovery(contact, item)
            elif message == item.state:
                # What blocks it may come just after the message
                self.judge_problem(contact, item, blocked and self.blocked_before)
            elif message in ('WARNING', 'CRITICAL', 'DOWN', 'UNREACHABLE'):
                # The state changed just after the message
                self.told[contact] = self.told_at = now
        if blocked:
            self.blocked_at = now
            self.blocked_minutes.append(now)
        if problem and not blocked and self.is_free(item):
            self.judge_silence(item)
        else:
            self.free_since = None
        if old_problem and item.state in ('OK', 'UP') and \
                item.notification_period.is_time_valid(time.time()):
            # Nagios does the same: a recovery during a block is lost
            if not blocked and not self.blocked_before:
                self.judge_missing_recovery(old_state)
            elif blocked and self.blocked_before:
                self.told = {}
        if item.state in ('OK', 'UP') and item.state_type == 'HARD' and not old_problem and \
                item.notification_period.is_time_valid(time.time()):
            self.told = {}

    def judge_problem(self, contact, item, blocked):
        now = self.test.minute
        if not self.problem or blocked:
            self.fail('%s is told %s, that is not a HARD problem or is blocked', contact,
                      item.state)
        if self.result_at < self.blocked_at:
            # No recent result: only if there is a good reason
            wait = min(WAIT, item.notification_interval or WAIT)
            if item.active_checks_enabled and self.test.poller_lost_at is None and \
                    self.checks_changed_at + item.check_interval + WAIT < now:
                self.fail('%s is told a problem seen at %d, blocked at %d, before the next check',
                          contact, self.result_at, self.blocked_at)
            if max(now - self.blocked_at, self.free_minutes) < wait - STEP:
                self.fail('%s is told a problem blocked at %d, too early', contact,
                          self.blocked_at)
        # The delay counts from the first failure, even SOFT
        if now < self.last_ok_at + item.first_notification_delay - STEP and not self.told:
            self.fail('%s is told before first_notification_delay', contact)
        if contact in self.told and not getattr(item, 'is_volatile', False):
            minute = self.told[contact]
            again = item.notification_interval and now - minute >= item.notification_interval - STEP
            if not again and self.other_state_at < minute and \
                    self.downtime_ended_at < minute:
                self.fail('%s is told twice: already at %d', contact, minute)
        self.told[contact] = now
        self.told_at = now

    def judge_recovery(self, contact, item):
        # Else the time of the message was in this step, and the recovery replaced it
        if contact not in self.told and (
                self.blocked_before or
                self.test.minute > self.changed_at + item.first_notification_delay + STEP):
            self.fail('%s is told %s, but does not know the problem', contact, item.state)
        self.told.pop(contact, None)

    def judge_missing_recovery(self, old_state):
        missing = [contact for contact in self.told if self.test.can_receive(contact)]
        if missing:
            self.fail('%s are not told that %s is over', missing, old_state)

    def judge_silence(self, item):
        """The problem can be told: it must have been, or be told soon"""
        now = self.test.minute
        if not item.active_checks_enabled:
            self.judge_silence_of_passive(item)
        if self.free_since is None:
            self.free_since = now
        since = max(self.free_since, self.changed_at)
        if self.checks_changed_at > since - WAIT:
            since = max(since, self.checks_changed_at) + WAIT
        if self.told_at >= self.changed_at:
            if not item.notification_interval:
                return
            since = max(since, self.told_at + item.notification_interval)
        limit = since + item.first_notification_delay + self.get_wait(item) + MARGIN
        if now > limit:
            self.fail('%s since %d, free since %d and told at %d: forgotten', item.state,
                      self.changed_at, self.free_since, self.told_at)


    def judge_silence_of_passive(self, item):
        """Whatever the blocks are, the time without any of them is limited"""
        due_at = self.changed_at + item.first_notification_delay
        if self.told_at >= self.changed_at:
            due_at = self.told_at + item.notification_interval
            if not item.notification_interval:
                return
        if self.free_since is not None:
            self.silent_minutes.append(self.test.minute)
        silence = STEP * sum(minute > due_at for minute in self.silent_minutes)
        if silence > self.get_wait(item) + MARGIN:
            self.fail('%s since %d, told at %d: forgotten, it could be told during %d minutes',
                      item.state, self.changed_at, self.told_at, silence)


class TestRandomLives(NotificationTest):

    def random_objects(self):
        """Hosts and services with random settings"""
        rand = self.rand
        settings = []
        objects = ''
        for name, line in (('web', 'parents srv'), ('passive', PASSIVE)):
            objects += HOST % (name, rand.choice(CONTACTS), rand.choice(('24x7', '24x7', 'day')),
                               rand.randint(1, 3), rand.choice((5, 5, 20, 60)),
                               rand.choice(INTERVALS), rand.choice((0, 0, 12)),
                               rand.choice(('d,r,f,s', 'd,u,r,f,s')), line)
        for number in range(10):
            host = rand.choice(('srv', 'srv', 'web', 'passive'))
            name = 's%d' % number
            line = PASSIVE if rand.random() < .3 else ''
            if number == 0:
                host, name = 'srv', 'master'
            elif number == 1:
                host, name, line = 'srv', 'slave', line + 'service_dependencies srv,master\n'
            volatile = rand.random() < .15
            settings.append((name, host))
            objects += SERVICE % (
                name, host, rand.choice(CONTACTS), rand.choice(('24x7', '24x7', 'day')),
                1 if volatile or PASSIVE in line else rand.randint(1, 4),
                rand.choice((2, 5, 20, 60, 240)), rand.choice(INTERVALS),
                rand.choice((0, 0, 0, 12, 40)), rand.random() < .3 and not volatile, volatile,
                line)
        return objects, ['srv', 'web', 'passive'] + ['%s/%s' % (h, n) for (n, h) in settings]

    def can_receive(self, contact):
        return contact == 'admin' or \
            self.sched.timeperiods.find_by_name('day').is_time_valid(time.time())

    def tell(self, line, *args):
        self.story.append('%5d %s' % (self.minute, line % args))

    def send(self, line, *args):
        line = line % args
        self.tell('%s', line)
        self.command(line)

    def later(self, minutes, function, *args):
        self.plan[self.minute + minutes].append((function, args))

    def set_code(self, judge, code):
        self.tell('%s is %d', judge.name, code)
        self.real[judge.name] = code
        self.codes[judge.item] = code
        if not judge.item.active_checks_enabled:
            self.passive(judge.item, code)

    def lose_the_poller(self):
        self.tell('the poller is lost')
        self.poller_lost_at = self.minute

    def find_the_poller(self):
        self.tell('the poller is back')
        self.poller_lost_at = None
        self.checks_changed()

    def checks_changed(self, *judges):
        for judge in judges or self.judges:
            judge.checks_changed_at = self.minute

    def restart_scheduler(self):
        self.tell('restart')
        # Else the messages of the last minute are sent again, see doc/dev/decisions.md
        self.sched.consume_results()
        self.restart()
        self.lose_checks()
        if self.poller_lost_at is not None:
            # The checks that are late are planned again
            self.checks_changed()

    def lose_checks(self):
        """No check runs when the poller is lost"""
        get_to_run_checks = self.sched.get_to_run_checks

        def give(do_checks, do_actions, **kwargs):
            if do_checks and self.poller_lost_at is not None:
                return []
            return get_to_run_checks(do_checks, do_actions, **kwargs)
        self.sched.get_to_run_checks = give

    def one_loop(self):
        """The reactionner also works between the two halves of the loop"""
        self.recurrent_works()
        self.send_notifications()
        self.run_checks()
        self.recurrent_works()
        self.send_notifications()

    def one_event(self):
        rand = self.rand
        judge = rand.choice(self.judges)
        item = judge.item
        kind = 'HOST' if item.my_type == 'host' else 'SVC'
        name = self.full_name(item)
        now = time.time()
        event = rand.random()
        if event < .45:
            codes = (OK, DOWN) if kind == 'HOST' else (OK, WARNING, CRITICAL, CRITICAL)
            self.set_code(judge, rand.choice(codes))
        elif event < .50:
            for other in self.judges:
                if rand.random() < .5:
                    self.set_code(other, OK)
        elif event < .62:
            start = rand.choice((0, 0, 10)) * 60
            fixed = rand.random() < .7
            self.send('SCHEDULE_%s_DOWNTIME;%s;%d;%d;%d;0;%d;admin;work', kind, name, now + start,
                      now + start + rand.choice((20, 60, 120)) * 60, fixed,
                      rand.choice((20, 60)) * 60)
        elif event < .67:
            self.send('ACKNOWLEDGE_%s_PROBLEM;%s;%d;0;0;admin;seen', kind, name,
                      rand.choice((1, 2)))
        elif event < .71:
            self.send('ACKNOWLEDGE_%s_PROBLEM_EXPIRE;%s;2;0;0;%d;admin;seen', kind, name,
                      now + rand.choice((10, 60)) * 60)
        elif event < .74:
            self.send('REMOVE_%s_ACKNOWLEDGEMENT;%s', kind, name)
        elif event < .80:
            self.send('DISABLE_%s_NOTIFICATIONS;%s', kind, name)
            self.later(rand.choice((20, 120)), self.send, 'ENABLE_%s_NOTIFICATIONS;%s', kind, name)
        elif event < .83:
            self.send('DISABLE_NOTIFICATIONS')
            self.later(rand.choice((10, 60)), self.send, 'ENABLE_NOTIFICATIONS')
        elif event < .87:
            self.send('CHANGE_%s_NOTIFICATION_TIMEPERIOD;%s;%s', kind, name,
                      rand.choice(('24x7', 'day')))
        elif event < .91:
            for minutes in range(0, 40, 4):
                self.later(minutes, self.set_code, judge, CRITICAL if minutes % 8 else OK)
        elif event < .94 and self.poller_lost_at is None:
            self.lose_the_poller()
            self.later(rand.choice((20, 90)), self.find_the_poller)
        else:
            self.restart_scheduler()

    def lose_ping(self, judge, code):
        """The host fails one check, whatever its real state is"""
        self.set_code(judge, code)
        if judge.item.active_checks_enabled:
            judge.item.schedule(force_time=time.time())

    def plan_losses(self):
        rand = random.Random(self.seed)
        for judge in self.judges:
            if '/' not in judge.name:
                every = rand.choice((4, 10, 14, 30, 32, 40, 60))
                for minute in range(rand.randint(30, 60) // 2 * 2, HOURS * 60 - 10, every):
                    self.plan[minute].append((self.lose_ping, (judge, DOWN)))
                    self.plan[minute + 2].append((self.lose_ping, (judge, OK)))

    def live(self, seed, losses=False):
        self.seed = seed
        self.rand = random.Random(seed)
        self.poller_lost_at = None
        self.story = []
        self.real = {}
        self.plan = defaultdict(list)
        objects, names = self.random_objects()
        self.short_names = [name.split('/')[-1] for name in names]
        self.start(objects)
        self.lose_checks()
        self.judges = [Judge(self, name) for name in names]
        self.wait(10, step=STEP)
        for judge in self.judges:
            if not judge.item.active_checks_enabled:
                self.passive(judge.item, OK)
        if losses:
            self.plan_losses()
        next_event = 30
        while self.minute < HOURS * 60:
            for function, args in self.plan.pop(self.minute, ()):
                function(*args)
            if self.minute >= next_event:
                self.one_event()
                next_event = self.minute + self.rand.choice((2, 10, 20, 40))
            if self.minute % 20 == 0:
                # Some of the passive services give their result regularly
                for judge in self.judges[::2]:
                    if not judge.item.active_checks_enabled:
                        self.passive(judge.item, self.real.get(judge.name, OK))
            self.sent = []
            for judge in self.judges:
                judge.look_before()
            self.wait(STEP, step=STEP)
            messages = defaultdict(list)
            for _, contact, message in self.sent:
                name, _, what = message.rpartition(' ')
                messages[name].append((contact, what))
                self.tell('message to %s: %s', contact, message)
            for judge in self.judges:
                state = (judge.state, judge.item.state_type)
                judge.look(messages[judge.item.get_name()])
                if (judge.item.state, judge.item.state_type) != state:
                    self.tell('%s %s %s', judge.name, judge.item.state, judge.item.state_type)


def add_test(seed, losses):
    def test(self):
        self.live(seed, losses)
    setattr(TestRandomLives, 'test_%s_%d' % ('losses' if losses else 'seed', seed), test)


for one_seed in SEEDS:
    add_test(one_seed, False)
for one_seed in SEEDS_WITH_LOSSES:
    add_test(one_seed, True)


if __name__ == '__main__':
    unittest.main()
