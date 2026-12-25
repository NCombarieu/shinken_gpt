#!/usr/bin/env python
# -*- coding: utf-8 -*-
#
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

# Python 3.11 removed inspect.getargspec(). A few legacy Shinken call sites
# still use the old API and only depend on the common ``args``/``defaults``
# attributes. Keep those paths operational while they are migrated in place.
import inspect
import os
import sys

if not hasattr(inspect, 'getargspec'):
    inspect.getargspec = inspect.getfullargspec

# Python 3.14 changed the default start method of multiprocessing on Linux from
# "fork" to "forkserver", which pickles what it gives to the new process. The
# manager, the workers and the external modules receive live objects (HTTP
# server, locks, local functions): keep "fork" for every process of Shinken,
# unless the program that imports it already chose a method.
if os.name == 'posix' and sys.version_info >= (3, 14):
    import multiprocessing

    if multiprocessing.get_start_method(allow_none=True) is None:
        multiprocessing.set_start_method('fork')
