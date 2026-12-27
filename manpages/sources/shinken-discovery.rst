=================
shinken-discovery
=================

------------------------------------------
Discover hosts and write their definitions
------------------------------------------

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

  **shinken-discovery** [-w] [-r *RUNNERS*] [--merge] [-c *CFG_INPUT*] -o *OUTPUT_DIR* [-m *MACRO=VALUE*]...

  **shinken-discovery** [-c *CFG_INPUT*] --db *DBMOD* | --backend *BACKEND* [--modules_path *MODULES_PATH*]

DESCRIPTION
===========

**shinken-discovery** launches the runners of its configuration, applies its rules to the data that
they give, and writes the definitions of the hosts and of the services that it found: one directory
for each host, in *OUTPUT_DIR*. Check these files before you load them.

Two runners are included:

* nmap: network discovery, which uses the nmap tool with sudo
* vsphere: VMware discovery, which uses the check_esx3.pl script and a vCenter

It is best to do the whole discovery in one pass, because a rule can use data from all the runners. A
runner with a filter is launched for each host that it matches.

What the runners give comes from the network: the characters that are special for a shell or for the
configuration are removed. The macros must be between quotes in the commands of the runners, because
their values can have spaces.

OPTIONS
=======

  --version                                 Show program's version number
  -h, --help                                Show this help message
  -c CFG_INPUT, --cfg-input=CFG_INPUT       Discovery configuration file.
                                            Default: /etc/shinken/discovery/discovery.cfg
  -o OUTPUT_DIR, --dir-output=OUTPUT_DIR    Existing directory where the results are written
  -w, --overwrite                           Overwrite the existing files (disabled by default)
  -r RUNNERS, --runners=RUNNERS             List of the first runners to launch (like nmap,vsphere).
                                            Default: all
  -m MACROS, --macros=MACROS                List of macros (like NMAPTARGETS=192.0.2.0/24).
                                            Should be the last argument
  --db=DBMOD                                Name of the module definition with the uri and the
                                            database of the MongoDB server where the hosts are
                                            written. Needs pymongo
  --backend=BACKEND                         Name of a module that writes the objects itself
  --modules_path=MODULES_PATH               Directory of this module. Default: modules_dir
  --merge                                   When several addresses get the same final host name, write
                                            only one host with the macros of all of them

EXIT STATUS
===========

  0 if the results are written, and 2 for a bad option or a bad configuration.
