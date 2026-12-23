#!/usr/bin/env python3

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

import sys

from shinken.log import logger


def do_doc(*_, port=None):
    logger.error("The documentation is now a set of Markdown files, in the doc directory of the "
                 "project: there is nothing to compile, nor to serve")
    sys.exit(2)


exports = {
    do_doc: {
        'keywords': ['doc-serve', 'doc-compile'],
        'args': [{'name': '--port', 'description': 'Ignored'}],
        'description': 'Removed: the documentation is in Markdown files'
    },
}
