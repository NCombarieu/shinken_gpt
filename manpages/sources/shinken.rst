=========
 shinken
=========

-----------------------------------------------
Shinken packages and description of the objects
-----------------------------------------------

:Author:            Thibault Cohen <thibault.cohen@savoirfairelinux.com>
:Date:              2026-12-23
:Version:           2.4.3
:Manual section:    8
:Manual group:      Shinken commands


SYNOPSIS
========

  **shinken** [OPTION]... *COMMAND* [ARGUMENT]...

  **shinken** --list

  **shinken** -h *COMMAND*

DESCRIPTION
===========

**shinken** installs packages (modules, plugins and configuration packs) from this machine, and
describes the properties of the objects of the configuration.

Without a command, it reads the commands from a prompt.

The shinken.io site does not exist any more: nothing is downloaded nor published.

COMMANDS
========

install --local [--force] [--modules-dir DIR] [--etc-dir DIR] *PACKAGE*
    Install a directory, or a tar or zip archive. It has a **package.json** file, with the name of
    the package, and one or several of these directories: **module** (its code goes in the
    *modules_dir* of shinken.cfg), **etc**, **pack**, **libexec** and **share**. The files of the
    configuration that already exist are kept, unless **--force** is given. The archives with a
    link, a device or a path outside of the package are refused.

update --local [--modules-dir DIR] *PACKAGE*
    Replace the code of a package that is already installed, but not its configuration.

inventory [*NAME*]...
    List the installed packages, and their files.

desc [*TYPE*]...
    List the properties of a type of object (host by default), with their default values.

The **publish**, **search**, **doc-serve** and **doc-compile** commands are removed: they only
say it, and return 2.

OPTIONS
=======

  --version                             Show program's version number and exit
  -l, --list                            List available commands
  --init                                Initialize/refill your shinken.ini file
  -D                                    Enable debug mode
  -c INICONFIG, --config=INICONFIG      Path to your shinken.ini file. Default: ~/.shinken.ini
  -v                                    Be more verbose
  -h, --help                            Print help

EXIT STATUS
===========

  0 if the command succeeded, 1 if it is unknown, and 2 after an error.

FILES
=====

~/.shinken.ini
    The directories of the packages (**[paths]** section). It is optional, and **--init** writes one
    with the default values.
