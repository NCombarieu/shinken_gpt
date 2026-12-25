===================
shinken-healthcheck
===================

---------------------------------------------------------
Show the state of the monitoring, or check a daemon of it
---------------------------------------------------------

:Date:              2026-12-25
:Version:           2.4.3
:Manual section:    8
:Manual group:      Shinken commands


SYNOPSIS
========

  **shinken-healthcheck** [--host *HOST*] [--port *PORT*] [--auth-user *CONTACT*] [--stale-after *SECONDS*] [--quiet] [--exit-nonzero-on-problem]

  **shinken-healthcheck** --daemon *ROLE* [--livestatus] [--daemon-host *HOST*] [--daemon-port *PORT*] [--ssl] [--max-loop-age *SECONDS*]

DESCRIPTION
===========

Without **--daemon**, the command asks Livestatus for the state of each host and of each service, and
prints them. A host or a service that was never checked is PENDING, and counts as a problem: this is
usual for a few minutes after the first start.

With **--daemon**, it checks one daemon, and prints one line. The daemon must answer, its main loop
must run, and it must have loaded the shared secret. The containers use it as their health check.

The command needs Python and nothing else: it also works on a machine without Shinken that can
connect to these ports.

OPTIONS
=======

  -h, --help                    Show this help message
  --host=HOST                   Address of Livestatus. Default: 127.0.0.1
  --port=PORT                   Port of Livestatus. Default: 50000
  --timeout=TIMEOUT             Seconds to wait for an answer. Default: 5
  --auth-user=CONTACT           Only show what this contact may see. Needed when the livestatus
                                module has require_authuser 1
  --stale-after=STALE_AFTER     Report the last check of an item when it is older than this number
                                of seconds. Default: 0, no report
  --no-color                    No colors, even on a terminal
  --quiet                       Only print the problems
  --exit-nonzero-on-problem     Exit with 1 if an item is not OK or UP, is PENDING, or has an old
                                check (see --stale-after)
  --daemon=ROLE                 Check this daemon: arbiter, broker, poller, reactionner, receiver or
                                scheduler. With auto, the one of this container
  --daemon-host=DAEMON_HOST     Address of the daemon. Default: the one that its configuration gives
                                on this machine, else localhost
  --daemon-port=DAEMON_PORT     Port of the daemon. Default: the one that its configuration gives on
                                this machine, else the usual port of its role
  --ssl                         The daemon uses TLS (use_ssl=1). Its certificate is not verified
  --max-loop-age=SECONDS        Report a daemon whose main loop has been stuck for longer, with 15
                                minutes more while it loads a configuration. 0: no check. Default:
                                $SHINKEN_MAX_LOOP_AGE, or 180
  --livestatus                  With --daemon: Livestatus must answer too (--host and --port)

EXIT STATUS
===========

  Without --daemon: 0, or 1 if there is a problem and --exit-nonzero-on-problem is given, or 2 if
  Livestatus does not answer.

  With --daemon: 0 if everything answers, and 1 otherwise.

  2 for a bad option.

ENVIRONMENT
===========

SHINKEN_MAX_LOOP_AGE
    Default value of --max-loop-age.

SHINKEN_CONFIG
    Directory of the configuration, instead of /etc/shinken.

EXAMPLES
========

Only the problems, with a check of more than 15 minutes among them::

    shinken-healthcheck --quiet --stale-after 900

The broker of this machine and its Livestatus::

    shinken-healthcheck --daemon broker --livestatus

SEE ALSO
========

**shinken-broker**\(8), **shinken-secret**\(8)
