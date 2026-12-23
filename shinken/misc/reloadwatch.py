# -*- coding: utf-8 -*-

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

"""For the modules of the broker: is a host deleted, or does it change scheduler?"""

import time


class ReloadWatch(object):
    """Which schedulers have sent all their objects since the beginning of a reload.

    At each reload the arbiter shares the hosts between the schedulers again, and each one
    sends its new objects when it is ready. When one of them does not have a host any more,
    another one may be about to send it: the modules keep this host until they know.

    A scheduler is known by its instance id. The arbiter numbers them from 0, so we know that
    a new one must come. We do not wait forever: it can be down, or another broker has it.
    """

    # Seconds
    RELOAD_TIME = 30

    def __init__(self):
        self.known = set()
        self.nb_instances = 0
        # The current reload, or the last one: its beginning, and who sent all its objects
        self.began = float('-inf')
        self.sent = set()

    def started(self, instance_id, data):
        """This scheduler begins to send its objects. ``data`` is the one of program_status."""
        self.known.add(instance_id)
        self.nb_instances = data.get('nb_instances', 0)  # an old scheduler does not say it

    def done(self, instance_id):
        """It sent all of them."""
        if instance_id not in self.known:
            return
        if instance_id in self.sent or self.is_too_late():
            self._new_reload()
        self.sent.add(instance_id)

    def removed(self, instance_id):
        """It is not in the configuration any more. Another one can have its hosts."""
        self.known.discard(instance_id)
        self.sent.discard(instance_id)
        if self.is_too_late():
            self._new_reload()

    def _new_reload(self):
        # What the schedulers sent was for the previous one
        self.sent.clear()
        self.began = time.monotonic()

    def is_too_late(self):
        return time.monotonic() - self.began > self.RELOAD_TIME

    def is_over(self):
        """Is a host really deleted, if the schedulers did not send it?"""
        return self.is_too_late() or self.sent.issuperset(
            self.known.union(range(self.nb_instances)))
