#!/usr/bin/python
# -*- coding: utf-8 -*-

# Copyright (C) 2009-2012:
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
# MERCHANTABILITY or FITNESS for A PARTICULAR PURPOSE.  See the
# GNU Affero General Public License for more details.
#
# You should have received a copy of the GNU Affero General Public License
# along with Shinken.  If not, see <http://www.gnu.org/licenses/>.

import threading
from collections import OrderedDict

from .livestatus_query_metainfo import CACHE_IMPOSSIBLE, CACHE_HISTORY, CACHE_STATES


class LiveStatusQueryCache(object):
    """
    The answers to the last requests, by category: see the metainfo module
    for what they contain and what makes them wrong.
    """

    # Number of answers, the oldest one leaves when there are too many
    max_answers = 100
    # A longer answer is not worth the memory
    max_rows = 10000

    def __init__(self):
        self.enabled = True
        self.lock = threading.Lock()
        self.answers = OrderedDict()  # (category, key of the query) -> answer
        # How many times each category was invalidated
        self.generations = {CACHE_STATES: 0, CACHE_HISTORY: 0}

    def disable(self):
        self.enabled = False

    def invalidate_category(self, category):
        """
        Throw away the answers of a category. For example, if there is a state
        change, we must recalculate the data for the tactical overview. To
        call after the change: an answer which is not finished may come from
        the old data, and will not be stored.
        """
        with self.lock:
            self.generations[category] += 1
            for key in [key for key in self.answers if key[0] == category]:
                del self.answers[key]

    def wipeout(self):
        for category in self.generations:
            self.invalidate_category(category)

    def get_cached_query(self, query):
        """
        query is only the metainfo part of the original query. Returns whether
        the answer can be stored, whether it is there, and the answer.
        """
        if not self.enabled or query.cache_category == CACHE_IMPOSSIBLE:
            return (False, False, [])
        key = (query.cache_category, query.key)
        with self.lock:
            query.cache_generation = self.generations[query.cache_category]
            if key not in self.answers:
                return (True, False, [])
            self.answers.move_to_end(key)
            return (True, True, self.answers[key])

    def cache_query(self, query, result):
        """Put the answer in the cache, if it still is the right one."""
        with self.lock:
            if query.cache_generation == self.generations[query.cache_category]:
                self.answers[(query.cache_category, query.key)] = result
                if len(self.answers) > self.max_answers:
                    self.answers.popitem(last=False)
