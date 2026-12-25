==============
shinken-secret
==============

--------------------------------------------------------
Create or check the secret shared by the Shinken daemons
--------------------------------------------------------

:Date:              2026-12-25
:Version:           2.4.3
:Manual section:    8
:Manual group:      Shinken commands


SYNOPSIS
========

  **shinken-secret** create [-f *FILE*] [-g *GROUP*]

  **shinken-secret** check [-f *FILE*]

DESCRIPTION
===========

The daemons only answer the requests that carry this secret. Create it once, then copy the file to
every machine that runs a daemon. The secret itself is never displayed.

The deb and rpm packages create the file when they are installed, and the first container that starts
does it in the volume of the six daemons.

COMMANDS
========

create [-f FILE] [-g GROUP]
    Create the file if it does not exist, and print its path. A file that is already there is never
    replaced: to change the secret, remove the file first, then restart all the daemons.

check [-f FILE]
    Check that the file can be used, and print its path. It is refused if it is missing, empty,
    open to every local user, or readable by root only.

The options of these commands:

* **-f**, **--file**: path of the file. Default: the variable SHINKEN_SHARED_SECRET_FILE, else the
  file that exists among those of the FILES section, else the first of them
* **-g**, **--group**: group that can read the file. Default: shinken when the command is run by
  root, else the current group

OPTIONS
=======

  -h, --help    Show this help message. After a command, show its options

EXIT STATUS
===========

  0 if the file can be used, 1 if it cannot, and 2 for a bad option.

ENVIRONMENT
===========

SHINKEN_SHARED_SECRET_FILE
    Path of the file, for this command and for the daemons.

FILES
=====

/etc/shinken/shared_secret
    The secret of an installation without containers.

/var/lib/shinken/shared_secret
    The secret of the containers, in their common volume.
