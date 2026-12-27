==============
shinken-reload
==============

------------------------------------------------------------
Check the configuration, then restart the arbiter to load it
------------------------------------------------------------

:Date:              2026-12-25
:Version:           2.4.3
:Manual section:    8
:Manual group:      Shinken commands


SYNOPSIS
========

  **shinken-reload** [-c *FILE*] [--force]

DESCRIPTION
===========

Shinken has no hot reload: the arbiter reads the configuration once, at its start.
**shinken-reload** checks the configuration, then stops the arbiter properly. Its container (restart
policy) or its systemd unit (Restart=always) starts it again. The other daemons go on working
meanwhile, and receive the new configuration.

When the arbiter could not start again, nothing is stopped: it keeps the current configuration, and
the errors are printed. They come from the configuration, or from what the arbiter needs at its
start: its account, its address, its directories, the shared secret, the TLS certificate. The
warnings of a valid configuration are printed too.

Run it on the machine or in the container of the arbiter. Run by root, the check uses the account of
the arbiter. With less rights than the arbiter, only the configuration is checked, and a line says it.

The external commands RELOAD_CONFIG and RESTART_PROGRAM use it, with the commands
**reload-shinken** and **restart-shinken** of the configuration.

OPTIONS
=======

  -h, --help                Show this help message
  -c FILE, --config=FILE    Main configuration file of the running arbiter, which is found by the
                            lock_file of this file. Default: shinken.cfg in $SHINKEN_CONFIG, else
                            in /etc/shinken
  --force                   Stop the arbiter even if neither a container nor a systemd service
                            starts it again. The configuration is checked anyway

EXIT STATUS
===========

  0 if the arbiter was told to stop, 1 if nothing was stopped (errors in the configuration, no
  arbiter here, or nothing to start it again), and 2 for a bad option.

ENVIRONMENT
===========

SHINKEN_CONFIG
    Directory of the configuration, instead of /etc/shinken.

EXAMPLES
========

With the deb and rpm packages::

    sudo shinken-reload

With containers::

    podman exec shinken-arbiter shinken-reload

SEE ALSO
========

**shinken-arbiter**\(8)
