==============
shinken-broker
==============

---------------------
Shinken broker daemon
---------------------

:Author:            Michael Leinartas,
                    Arthur Gautier,
                    David Hannequin,
                    Thibault Cohen
:Date:              2026-12-23
:Version:           2.4.3
:Manual section:    8
:Manual group:      Shinken commands


SYNOPSIS
========

  **shinken-broker** [-dr] [-c *CONFIGFILE*] [--debugfile *DEBUGFILE*]

DESCRIPTION
===========

Shinken broker daemon.

The **shinken-broker**'s role is to export and manage data from schedulers (such as status). The management itself is done by modules.

The following modules are included:

* **livestatus**: the Livestatus protocol, for Thruk and the other interfaces
* **logstore-sqlite** and **logstore-null**: where the livestatus module keeps the logs, or not
* **status-webui**: a small page with the state of the hosts and of the services

Several modules can be enabled at the same time.

OPTIONS
=======

  -c INI-CONFIG-FILE, --config=INI-CONFIG-FILE  Config file
  -d, --daemon                                  Run in daemon mode
  -r, --replace                                 Replace previous running broker
  -h, --help                                    Show this help message
  --version                                     Show program's version number 
  --debugfile=DEBUGFILE                         Enable debug logging to *DEBUGFILE*
  -p PROFILE, --profile=PROFILE                 Dump a profile file. Need the python cProfile librairy
  --verbose                                 Log at INFO level on the console
  --debug                                   Log at DEBUG level on the console and in the log files
  --json-logs                               Emit one JSON object per log line (for log aggregation)
  --logfile=FILE                            Also write the logs to *FILE*
