#!/usr/bin/env python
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

"""A module or a worker must not free what belongs to the threads of its daemon."""

import gc

import pytest

from shinken.basemodule import BaseModule
from shinken.http_client import HTTPClient, HTTPException
from shinken.objects.module import Module
from shinken.worker import Worker


class GarbageCollector(BaseModule):
    def main(self):
        gc.collect()


class GarbageCollectorWorker(Worker):
    def do_work(self, s, returns_queue, c):
        gc.collect()


def start_module():
    conf = Module({"module_name": "module", "module_type": "module"})
    conf.properties = {"external": True}
    module = GarbageCollector(conf)
    module.start()
    return module.process


def start_worker():
    worker = GarbageCollectorWorker(1, None, None, 1)
    worker.start()
    return worker._process


@pytest.mark.parametrize("start", [start_module, start_worker])
def test_connection_in_the_garbage_of_the_daemon(start):
    # curl looks for the address of a name in a thread, and waits for its end when the
    # connection is freed: in the child, this thread does not exist
    client = HTTPClient("scheduler.example.com", 1)
    with pytest.raises(HTTPException):
        client.get("ping")
    gc.disable()
    try:
        client.myself = client
        del client
        process = start()
    finally:
        gc.enable()
    process.join(20)
    code = process.exitcode
    process.kill()
    assert code == 0
