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
# MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
# GNU Affero General Public License for more details.
#
# You should have received a copy of the GNU Affero General Public License
# along with Shinken.  If not, see <http://www.gnu.org/licenses/>.

import re

# The C0 (but the tabulation), DEL and C1 control characters, and the Unicode
# line and paragraph separators.
_CONTROL_CHARACTERS = re.compile(r'[\x00-\x08\x0a-\x1f\x7f-\x9f\u2028\u2029]')


def split_lines(data):
    """Split a request into its lines, without their line ends.

    Only a line feed, which may follow a carriage return, ends a line of the
    protocol. ``str.splitlines()`` also cuts on several control characters
    and on U+0085, U+2028 and U+2029: with it, the end of a comment could be
    read as another header, or as another COMMAND.
    """
    return [line.rstrip('\r') for line in data.split('\n')]


def replace_control_characters(text):
    """Replace each control character by a space, for a value which goes to
    an external command or to a log line."""
    return _CONTROL_CHARACTERS.sub(' ', text)
