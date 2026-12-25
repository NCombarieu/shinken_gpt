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


def do_desc(*types, cls='host'):
    # It loads a lot of code, that the other commands do not need
    from shinken.objects.config import Config

    known = {name: values[0] for name, values in Config.types_creations.items()}
    known.update({values[2]: values[0] for values in Config.types_creations.values()})
    for name in types or [cls]:
        if name not in known:
            logger.error("Unknown type %s, choose one of: %s", name,
                         ', '.join(sorted(Config.types_creations)))
            sys.exit(2)
        if len(types) > 1:
            print("%s:" % name)
        for prop, entry in sorted(known[name].properties.items()):
            print(prop, '(required)' if entry.required else '(%s)' % entry.default)


exports = {
    do_desc: {
        'keywords': ['desc'],
        'args': [
            {'name': 'types', 'description': 'Types of object: host, service, contact...'},
            {'name': '--cls', 'default': 'host', 'description': 'The same, for one type'},
        ],
        'description': 'List the properties of a type of object, with their default values'
    },
}
