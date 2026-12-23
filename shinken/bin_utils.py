#!/usr/bin/env python3
"""Common utilities for Shinken daemon entry points.

Provides:
- Command-line option parsing shared across all daemons
- Structured logging setup
- Version and help text
"""

from shinken.cli_compat import optparse
import cProfile
import logging
import os
from pathlib import Path
from typing import Optional, Tuple

from shinken.log import logger
from shinken.structured_logging import setup_logging


LOGGING_OPTION_DESTS = ('verbose', 'debug', 'json_logs', 'log_file')


def add_logging_options(parser: optparse.OptionParser) -> None:
    """Add logging controls without reintroducing daemon-specific parsers."""
    parser.add_option('--verbose', action='store_true', default=False,
                      help='Log at INFO level on the console, whatever log_level is')
    parser.add_option('--debug', action='store_true', default=False,
                      help='Log at DEBUG level on the console and in the log files')
    parser.add_option('--json-logs', action='store_true', default=False,
                      help='Emit structured JSON logs')
    parser.add_option('--logfile', dest='log_file', metavar='FILE', default=None,
                      help='Also write logs to FILE')


def daemon_kwargs(options: optparse.Values) -> dict:
    """Return parsed options without the logging controls.

    Daemon constructors do not accept the logging options, and ``debug`` would
    clash with the ``debug`` keyword computed from ``--debugfile``.
    """
    return {key: value for key, value in vars(options).items()
            if key not in LOGGING_OPTION_DESTS}


def run_daemon(daemon, profile_file: Optional[str] = None) -> None:
    """Run a daemon until its end, and tell where its main thread spent its time.

    Args:
        daemon: The daemon, not started
        profile_file: File to write for the ``pstats`` module, None for no profile
    """
    if not profile_file:
        daemon.main()
        return
    # The daemon will change its directory
    profile_file = os.path.abspath(profile_file)
    profile = cProfile.Profile()
    try:
        profile.runcall(daemon.main)
    finally:
        # Also when the daemon ends with sys.exit()
        profile.dump_stats(profile_file)


def setup_logging_from_options(
    daemon_name: str,
    options: optparse.Values,
) -> logging.Logger:
    """Configure logging based on command-line options.

    Args:
        daemon_name: Name of the daemon (e.g., 'shinken-arbiter')
        options: Parsed command-line options

    Returns:
        Configured logger
    """
    level = 'WARNING'
    if options.debug or options.verbose:
        level = 'DEBUG' if options.debug else 'INFO'
        # The daemon will read log_level later, and this is the one that wins
        logger.forced_level = level
        logger.setLevel(level)

    # Convert log_file to Path if provided
    log_file = None
    if hasattr(options, 'log_file') and options.log_file:
        log_file = Path(options.log_file)

    return setup_logging(
        daemon_name,
        level=level,
        json_format=getattr(options, 'json_logs', False),
        log_file=log_file,
    )
