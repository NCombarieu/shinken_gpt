#!/usr/bin/env python3
#
# Copyright (C) 2009-2012:
#    Gabes Jean, naparuba@gmail.com
#    Gerhard Lausser, Gerhard.Lausser@consol.de
#    Gregory Starck, g.starck@gmail.com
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

import os
import subprocess
import sys

from shinken.cli_compat import optparse

VERSION = '1.0'


def p_debug(message):
    if debug:
        print('DEBUG:', message)


def get_elements(line):
    elements = line.split('|', 2)
    if len(elements) < 2:
        p_debug("Not a good line: %r" % line)
        return None
    return elements


def read_password(path):
    try:
        with open(path, encoding='utf-8') as handle:
            return handle.readline().rstrip('\r\n')
    except (OSError, ValueError) as exp:
        print('Error reading the password file %s: %s' % (path, exp))
        sys.exit(2)


parser = optparse.OptionParser(
    "%prog [options] -H HOSTADRESS -u DOMAIN\\USER --password-file FILE",
    version="%prog " + VERSION,
)
parser.add_option('-H', '--hostname', help='Hostname to scan')
parser.add_option('-u', '--user', default='guest',
                  help="Username to scan with. Default to '%(default)s'")
parser.add_option('-p', '--password',
                  help="Password of your user. Default to ''. All the users of this machine can "
                  "see it in the list of the processes: prefer --password-file, or the "
                  "SHINKEN_SMB_PASSWORD environment variable")
parser.add_option('--password-file', help='File with the password in its first line')
parser.add_option('-d', '--debug', action='store_true', help='Debug mode')

opts, _args = parser.parse_args()

if not opts.hostname:
    parser.error('Requires one host to scan (option -H)')

hostname = opts.hostname
user = opts.user
debug = opts.debug
password = opts.password
if password is None and opts.password_file is not None:
    password = read_password(opts.password_file)
if password is None:
    password = os.environ.get('SHINKEN_SMB_PASSWORD', '')

# smbclient reads the password in its environment, that the other users of this machine
# cannot see. Without a password, "user%" keeps it from asking for one.
environment = dict(os.environ)
environment.pop('PASSWD', None)
if password:
    environment['PASSWD'] = password
else:
    user += '%'
cmd = ['smbclient', '--user', user, '--grepable', '-L', hostname]
p_debug('Launching command %s' % cmd)

try:
    process = subprocess.Popen(
        cmd,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        env=environment,
    )
except OSError as exp:
    print('Error in launching command:', cmd, exp)
    raise SystemExit(2)

p_debug('Try to communicate with the subprocess')
stdoutdata, stderrdata = process.communicate()

if process.returncode != 0:
    print("Error: the share scanner return an error: '%s'" % (stderrdata + stdoutdata))
    raise SystemExit(2)

disks = []
printers = []
p_debug('Good return' + stdoutdata)

for line in stdoutdata.splitlines():
    elements = get_elements(line.strip())
    if not elements:
        continue
    typ, sharename, _desc = elements
    if typ == 'Printer':
        printers.append(sharename)
    if typ == 'Disk' and not sharename.endswith('$'):
        disks.append(sharename)

if disks:
    print('%s::shares_detected=1' % hostname)
    print('%s::_shares=%s' % (hostname, ','.join(disks)))

if printers:
    print('%s::printers_detected=1' % hostname)
    print('%s::_printers=%s' % (hostname, ','.join(printers)))
