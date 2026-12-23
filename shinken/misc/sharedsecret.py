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

"""Secret shared by the daemons to authenticate their HTTP exchanges.

Whoever reaches the port of a daemon could read the configuration or make a
poller run commands. Each request between daemons therefore carries, in the
:data:`HEADER` header, a secret read from a file: the same on every machine,
readable by the daemons only. The command ``shinken-secret`` creates it.

The secret itself must never be logged or printed.
"""

import os
import secrets
import tempfile

HEADER = 'X-Shinken-Token'

# Path of the file, when the option shared_secret_file is not set
ENV_VARIABLE = 'SHINKEN_SHARED_SECRET_FILE'

# Looked for, in this order, when neither the option nor the variable is set:
# native installation, then containers (volume shared by the six daemons)
DEFAULT_FILES = ('/etc/shinken/shared_secret', '/var/lib/shinken/shared_secret')

NO_SECRET = ('no shared secret found (neither shared_secret_file nor %s is set, and there is no '
             '%s): the daemons only answer /ping, they refuse any other request. Create the '
             'secret with "shinken-secret create", copy it to every machine running a daemon, '
             'then restart the daemons'
             % (ENV_VARIABLE, ' nor '.join(DEFAULT_FILES)))


class SharedSecretError(Exception):
    """The file of the shared secret cannot be used."""


def find_secret_file(configured=''):
    """Return the path of the file to read, '' when there is none.

    A path given by the option ``configured`` or by the environment is returned
    even if the file does not exist: using another file instead would hide the
    mistake.
    """
    explicit = configured or os.environ.get(ENV_VARIABLE)
    if explicit:
        return os.path.abspath(explicit)
    for path in DEFAULT_FILES:
        if os.path.lexists(path):
            return path
    return ''


def read_secret(path):
    """Return the secret held by the file.

    :raise SharedSecretError: if it is missing, unreadable, empty or not usable
        in an HTTP header
    """
    try:
        with open(path, 'rb') as secret_file:
            content = secret_file.read().strip()
    except OSError as exp:
        raise SharedSecretError('cannot read the shared secret file %s: %s'
                                % (path, exp.strerror)) from exp
    if not content:
        raise SharedSecretError('the shared secret file %s is empty' % path)
    if not all(0x21 <= byte <= 0x7e for byte in content):
        raise SharedSecretError('the shared secret file %s must hold a single word of '
                                'printable ASCII characters' % path)
    return content.decode('ascii')


def load_secret(configured=''):
    """Return the secret of this daemon, '' when none was ever created.

    :raise SharedSecretError: if the file to use is not valid
    """
    path = find_secret_file(configured)
    return read_secret(path) if path else ''


def create_secret_file(path, gid=-1):
    """Create the file with a random secret, unless it exists.

    Several daemons can do it at the same time: the file appears complete, only
    once, and the others keep it.

    :param int gid: group that can read the file, -1 for the current one
    :return: True if the file was created, False if it was already there
    """
    if os.path.lexists(path):
        return False
    fd, temporary = tempfile.mkstemp(prefix='.shared_secret.', dir=os.path.dirname(path) or '.')
    try:
        with os.fdopen(fd, 'w') as secret_file:
            secret_file.write(secrets.token_hex(32) + '\n')
            secret_file.flush()
            os.fchown(fd, -1, gid)
            os.fchmod(fd, 0o640)
            os.fsync(fd)
        try:
            # Unlike rename(), link() never replaces an existing file
            os.link(temporary, path)
        except FileExistsError:
            return False
        return True
    finally:
        os.unlink(temporary)
