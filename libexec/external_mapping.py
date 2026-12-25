#!/usr/bin/env python3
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

r"""
This program transforms a flat dependency file into a json one so it
can be loaded in hot_dependencies_arbiter module. This module is not shipped
with this version of Shinken, and nothing else reads the json file.

The input file format is:
  host1 ":" vm1
  host2 ":" vm2
  ...

Spaces around host- and vm-names will be stripped. Void lines and lines
starting with a `#` will be ignored.

With this module, you can get a live update of your dependency tree in shinken
for your xen/virtualbox/qemu. All you have to do is finding a way to
modify this flat file when you do a live migration.

For example, you can use a script like this in your crontab::

  dsh -Mc -g mydom0group 'xm list' | \
      awk "/vm-/ { print \$1 }"' > /tmp/shinken_flat_mapping

"""


import json
import os
import sys

try:
    from shinken.cli_compat import optparse
except ImportError:  # running outside an installed Shinken
    import optparse

VERSION = '0.2'


def read_mapping(input_file, type):
    """Return the (parent, child) couples of the flat file."""
    links = []
    with open(input_file, encoding='utf-8') as flatmappingfile:
        for number, line in enumerate(flatmappingfile, 1):
            line = line.strip()
            if not line or line.startswith('#'):
                continue
            names = [name.strip() for name in line.split(':')]
            if len(names) < 2 or not names[0] or not names[1]:
                raise ValueError("%s line %d: expected parent:child" % (input_file, number))
            links.append(((type, names[0]), (type, names[1])))
    return links


def main(input_file, output_file, type):
    try:
        # Check if input_file is newer than output_file
        if os.path.exists(output_file):
            if os.path.getmtime(output_file) >= os.path.getmtime(input_file):
                print("Nothing to do")
                return
        links = read_mapping(input_file, type)
        # The reader never sees a partial file, and keeps the last one after an error
        with open(output_file + '.tmp', 'w', encoding='utf-8') as jsonmappingfile:
            json.dump(links, jsonmappingfile)
        os.replace(output_file + '.tmp', output_file)
    except (OSError, ValueError) as exp:
        print("Error: %s" % exp, file=sys.stderr)
        sys.exit(2)


if __name__ == "__main__":
    parser = optparse.OptionParser(
        version="Shinken external flat mapping file to json mapping %s" % VERSION)
    parser.add_option("-o", "--output", dest='output_file',
                      default='/tmp/external_mapping_file.json',
                      help="Path of the generated json mapping file.")
    parser.add_option("-i", "--input", dest='input_file',
                      default='/tmp/shinken_flat_mapping',
                      help="Path of the flat mapping input file.")
    parser.add_option("-t", "--type", dest='type',
                      default='host', help='it is a service or host dependency. ( host | service. Default : host)')

    opts, args = parser.parse_args()
    if args:
        parser.error("does not take any positional arguments")

    if opts.type not in ('host', 'service'):
        parser.error("the type must be host or service")

    main(**vars(opts))
