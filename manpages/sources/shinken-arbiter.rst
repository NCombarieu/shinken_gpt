===============
shinken-arbiter
===============

----------------------
Shinken arbiter daemon
----------------------

:Author:            Michael Leinartas,
                    Arthur Gautier,
                    David Hannequin,
                    Thibault Cohen
:Date:              2026-10-31
:Version:           2.4.3
:Manual section:    8
:Manual group:      Shinken commands


SYNOPSIS
========

  **shinken-arbiter** [-dr] [-c *CONFIGFILE*] [--debugfile *DEBUGFILE*]
  **shinken-arbiter** -v [-c *CONFIGFILE*]

DESCRIPTION
===========

Shinken arbiter daemon

The **shinken-arbiter** daemon reads the configuration, divides it into parts
(N schedulers = N parts), and distributes them to the appropriate Shinken daemons.
Additionally, it manages the high availability features: if a particular daemon dies,
it re-routes the configuration managed by this failed  daemon to the configured spare.
Finally, it receives input from users (such as external commands from nagios.cmd) and
routes them to the appropriate daemon. There can only be one active arbiter in the
architecture.


OPTIONS
=======

  -v, --verify-config                       Verify config file and exit
  -c CONFIGFILE, --config=CONFIGFILE        Main configuration file (shinken.cfg). Multiple -c can be used, it will be like if all files was just one
  -d, --daemon                              Run in daemon mode
  -r, --replace                             Replace previous running arbiter
  -h, --help                                Show this help message
  --version                                 Show program's version number
  --debugfile=DEBUGFILE                     Enable debug logging to *DEBUGFILE*
  -p PROFILE, --profile=PROFILE             Dump a profile file. Need the python cProfile librairy
  -a ANALYSE, --analyse=ANALYSE             Dump an analyse statistics file, for support
  -n ARB_NAME, --name=ARB_NAME              Give the arbiter name to use. Optionnal, will use the hostaddress if not provide to find it.
  --dump_conf=FILE                          Write the configuration in this JSON file, as the arbiter understood it. WARNING: with the passwords it holds (contacts, macros, commands). Only you can read the file. Add -v to stop there
  --verbose                                 Log at INFO level on the console
  --debug                                   Log at DEBUG level on the console and in the log files
  --json-logs                               Emit one JSON object per log line (for log aggregation)
  --logfile=FILE                            Also write the logs to *FILE*
