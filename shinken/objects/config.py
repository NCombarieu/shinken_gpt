#!/usr/bin/python
# -*- coding: utf-8 -*-

# Copyright (C) 2009-2014:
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

""" Config is the class to read, load and manipulate the user
 configuration. It read a main cfg (nagios.cfg) and get all informations
 from it. It create objects, make link between them, clean them, and cut
 them into independent parts. The main user of this is Arbiter, but schedulers
 use it too (but far less)"""

import re
import string
import os
import socket
import time
import itertools
import random
import tempfile
import json

import pickle
from shinken.imports import StringIO
from .item import Item
from .timeperiod import Timeperiod, Timeperiods
from .service import Service, Services
from .command import Command, Commands
from .resultmodulation import Resultmodulation, Resultmodulations
from .businessimpactmodulation import Businessimpactmodulation, Businessimpactmodulations
from .escalation import Escalation, Escalations
from .serviceescalation import Serviceescalation, Serviceescalations
from .hostescalation import Hostescalation, Hostescalations
from .host import Host, Hosts
from .hostgroup import Hostgroup, Hostgroups
from .realm import Realm, Realms
from .contact import Contact, Contacts
from .contactgroup import Contactgroup, Contactgroups
from .notificationway import NotificationWay, NotificationWays
from .checkmodulation import CheckModulation, CheckModulations
from .macromodulation import MacroModulation, MacroModulations
from .servicegroup import Servicegroup, Servicegroups
from .servicedependency import Servicedependency, Servicedependencies
from .hostdependency import Hostdependency, Hostdependencies
from .module import Module, Modules
from .discoveryrule import Discoveryrule, Discoveryrules
from .discoveryrun import Discoveryrun, Discoveryruns
from .hostextinfo import HostExtInfo, HostsExtInfo
from .serviceextinfo import ServiceExtInfo, ServicesExtInfo
from .trigger import Triggers
from .pack import Packs
from shinken.util import split_semicolon, bytes_to_unicode
from shinken.objects.arbiterlink import ArbiterLink, ArbiterLinks
from shinken.objects.schedulerlink import SchedulerLink, SchedulerLinks
from shinken.objects.reactionnerlink import ReactionnerLink, ReactionnerLinks
from shinken.objects.brokerlink import BrokerLink, BrokerLinks
from shinken.objects.receiverlink import ReceiverLink, ReceiverLinks
from shinken.objects.pollerlink import PollerLink, PollerLinks
from shinken.graph import Graph
from shinken.log import logger
from shinken.macroresolver import MacroResolver
from shinken.property import (UnusedProp, BoolProp, IntegerProp, CharProp,
                              StringProp, LogLevelProp, ListProp, ToGuessProp,
                              PythonizeError)
from shinken.daemon import get_cur_user, get_cur_group
from shinken.util import jsonify_r, string_decode, string_encode, read_text_file


no_longer_used_txt = ('This parameter is not longer take from the main file, but must be defined '
                      'in the status_dat broker module instead. But Shinken will create you one '
                      'if there are no present and use this parameter in it, so no worry.')
not_interresting_txt = 'We do not think such an option is interesting to manage.'
no_longer_shinken_io_txt = 'The service shinken.io no longer exists.'

# For the configurations sent to the other daemons: binary, so smaller and faster than the
# protocol 0, and a fixed one because they may not run the same version of Python
CONF_PICKLE_PROTOCOL = 4


class Config(Item):
    cache_path = "objects.cache"
    my_type = "config"

    # Properties:
    # *required: if True, there is not default, and the config must put them
    # *default: if not set, take this value
    # *pythonize: function call to
    # *class_inherit: (Service, 'blabla'): must set this property to the
    #  Service class with name blabla
    #  if (Service, None): must set this property to the Service class with
    #  same name
    # *unused: just to warn the user that the option he use is no more used
    #  in Shinken
    # *usage_text: if present, will print it to explain why it's no more useful
    properties = {
        'prefix':
            StringProp(default='/usr/local/shinken/'),

        'workdir':
            StringProp(default='/var/run/shinken/'),

        'config_base_dir':
            StringProp(default=''),  # will be set when we will load a file

        'modules_dir':
            StringProp(default='/var/lib/shinken/modules'),

        # When two objects have the same name and the same definition_order:
        # loose keeps the last one with a warning, strict is an error
        'conflict_policy':
            StringProp(default='loose'),

        'use_local_log':
            BoolProp(default=True),

        'log_level':
            LogLevelProp(default='WARNING'),

        # Number of old log files kept, 0 for all
        'log_backup_count':
            IntegerProp(default=5),

        'local_log':
            StringProp(default='/var/log/shinken/arbiterd.log'),

        'log_file':
            UnusedProp(text=no_longer_used_txt),

        'object_cache_file':
            UnusedProp(text=no_longer_used_txt),

        'precached_object_file':
            UnusedProp(text='Shinken does not use precached_object_files. Skipping.'),

        'resource_file':
            StringProp(default='/tmp/resources.txt'),

        'temp_file':
            UnusedProp(text='Temporary files are not used in the shinken architecture. Skipping'),

        'status_file':
            UnusedProp(text=no_longer_used_txt),

        'status_update_interval':
            UnusedProp(text=no_longer_used_txt),

        'shinken_user':
            StringProp(default=get_cur_user()),

        'shinken_group':
            StringProp(default=get_cur_group()),

        'enable_notifications':
            BoolProp(default=True, class_inherit=[(Host, None), (Service, None), (Contact, None)]),

        'execute_service_checks':
            BoolProp(default=True, class_inherit=[(Service, 'execute_checks')]),

        'accept_passive_service_checks':
            BoolProp(default=True, class_inherit=[(Service, 'accept_passive_checks')]),

        'execute_host_checks':
            BoolProp(default=True, class_inherit=[(Host, 'execute_checks')]),

        'accept_passive_host_checks':
            BoolProp(default=True, class_inherit=[(Host, 'accept_passive_checks')]),

        'enable_event_handlers':
            BoolProp(default=True, class_inherit=[(Host, None), (Service, None)]),

        'log_rotation_method':
            CharProp(managed=False, default='d',
                     help='there is always one log file for each day'),

        'log_archive_path':
            StringProp(default='/usr/local/shinken/var/archives'),
        'check_external_commands':
            BoolProp(default=True),

        'command_check_interval':
            UnusedProp(text='another value than look always the file is useless, so we fix it.'),

        'command_file':
            StringProp(default=''),

        'external_command_buffer_slots':
            UnusedProp(text='We do not limit the external command slot.'),

        'check_for_updates':
            UnusedProp(text='network administrators will never allow such communication between '
                            'server and the external world. Use your distribution packet manager '
                            'to know if updates are available or go to the '
                            'http://www.shinken-monitoring.org website instead.'),

        'bare_update_checks':
            UnusedProp(text=None),

        'lock_file':
            StringProp(default='/var/run/shinken/arbiterd.pid'),

        'retain_state_information':
            UnusedProp(text='sorry, retain state information will not be implemented '
                            'because it is useless.'),

        'state_retention_file':
            StringProp(default=''),

        'retention_update_interval':
            IntegerProp(default=60),

        'use_retained_program_state':
            BoolProp(default=True),

        'use_retained_scheduling_info':
            UnusedProp(text=not_interresting_txt),

        'retained_host_attribute_mask':
            UnusedProp(text=not_interresting_txt),

        'retained_service_attribute_mask':
            UnusedProp(text=not_interresting_txt),

        'retained_process_host_attribute_mask':
            UnusedProp(text=not_interresting_txt),

        'retained_process_service_attribute_mask':
            UnusedProp(text=not_interresting_txt),

        'retained_contact_host_attribute_mask':
            UnusedProp(text=not_interresting_txt),

        'retained_contact_service_attribute_mask':
            UnusedProp(text=not_interresting_txt),

        'use_syslog':
            BoolProp(default=False),

        'log_notifications':
            BoolProp(default=True, class_inherit=[(Host, None), (Service, None)]),

        'log_service_retries':
            BoolProp(managed=False, default=True, help='the SOFT states are always logged'),

        'log_host_retries':
            BoolProp(managed=False, default=True, help='the SOFT states are always logged'),

        'log_event_handlers':
            BoolProp(default=True, class_inherit=[(Host, None), (Service, None)]),

        'log_initial_states':
            BoolProp(default=True, class_inherit=[(Host, None), (Service, None)]),

        'log_external_commands':
            BoolProp(default=True),

        # The new poller receives the checks of its realm, with the passwords they contain
        'allow_add_simple_poller':
            BoolProp(default=False),

        'log_passive_checks':
            BoolProp(default=True),

        'global_host_event_handler':
            StringProp(default='', class_inherit=[(Host, 'global_event_handler')]),

        'global_service_event_handler':
            StringProp(default='', class_inherit=[(Service, 'global_event_handler')]),

        'sleep_time':
            UnusedProp(text='this deprecated option is useless in the shinken way of doing.'),

        'service_inter_check_delay_method':
            UnusedProp(text='This option is useless in the Shinken scheduling. '
                            'The only way is the smart way.'),

        'max_service_check_spread':
            IntegerProp(default=30, class_inherit=[(Service, 'max_check_spread')]),

        'service_interleave_factor':
            UnusedProp(text='This option is useless in the Shinken scheduling '
                            'because it use a random distribution for initial checks.'),

        'max_concurrent_checks':
            UnusedProp(text='Limiting the max concurrent checks is not helpful '
                            'to got a good running monitoring server.'),

        'check_result_reaper_frequency':
            UnusedProp(text='Shinken do not use reaper process.'),

        'max_check_result_reaper_time':
            UnusedProp(text='Shinken do not use reaper process.'),

        'check_result_path':
            UnusedProp(text='Shinken use in memory returns, not check results on flat file.'),

        'max_check_result_file_age':
            UnusedProp(text='Shinken do not use flat file check resultfiles.'),

        'host_inter_check_delay_method':
            UnusedProp(text='This option is unused in the Shinken scheduling because distribution '
                            'of the initial check is a random one.'),

        'max_host_check_spread':
            IntegerProp(default=30, class_inherit=[(Host, 'max_check_spread')]),

        'interval_length':
            IntegerProp(default=60, class_inherit=[(Host, None), (Service, None)]),

        'auto_reschedule_checks':
            BoolProp(managed=False, default=True),

        'auto_rescheduling_interval':
            IntegerProp(managed=False, default=1),

        'auto_rescheduling_window':
            IntegerProp(managed=False, default=180),

        'use_aggressive_host_checking':
            BoolProp(default=False, class_inherit=[(Host, None)]),

        'translate_passive_host_checks':
            BoolProp(managed=False, default=True),

        'passive_host_checks_are_soft':
            BoolProp(managed=False, default=True),

        'enable_predictive_host_dependency_checks':
            BoolProp(managed=False,
                     default=True,
                     class_inherit=[(Host, 'enable_predictive_dependency_checks')]),

        'enable_predictive_service_dependency_checks':
            BoolProp(managed=False, default=True),

        'cached_host_check_horizon':
            IntegerProp(default=0, class_inherit=[(Host, 'cached_check_horizon')]),


        'cached_service_check_horizon':
            IntegerProp(default=0, class_inherit=[(Service, 'cached_check_horizon')]),

        'use_large_installation_tweaks':
            UnusedProp(text='this option is deprecated because in shinken it is just an alias '
                            'for enable_environment_macros=0'),

        'free_child_process_memory':
            UnusedProp(text='this option is automatic in Python processes'),

        'child_processes_fork_twice':
            UnusedProp(text='fork twice is not use.'),

        'enable_environment_macros':
            BoolProp(default=True, class_inherit=[(Host, None), (Service, None)]),

        'enable_flap_detection':
            BoolProp(default=True, class_inherit=[(Host, None), (Service, None)]),

        'low_service_flap_threshold':
            IntegerProp(default=20, class_inherit=[(Service, 'global_low_flap_threshold')]),

        'high_service_flap_threshold':
            IntegerProp(default=30, class_inherit=[(Service, 'global_high_flap_threshold')]),

        'low_host_flap_threshold':
            IntegerProp(default=20, class_inherit=[(Host, 'global_low_flap_threshold')]),

        'high_host_flap_threshold':
            IntegerProp(default=30, class_inherit=[(Host, 'global_high_flap_threshold')]),

        'soft_state_dependencies':
            BoolProp(managed=False, default=False),

        'service_check_timeout':
            IntegerProp(default=60, class_inherit=[(Service, 'check_timeout')]),

        'host_check_timeout':
            IntegerProp(default=30, class_inherit=[(Host, 'check_timeout')]),

        'timeout_exit_status':
            IntegerProp(default=2),

        'event_handler_timeout':
            IntegerProp(default=30, class_inherit=[(Host, None), (Service, None)]),

        'notification_timeout':
            IntegerProp(default=30, class_inherit=[(Host, None), (Service, None)]),

        'ocsp_timeout':
            IntegerProp(default=15, class_inherit=[(Service, None)]),

        'ochp_timeout':
            IntegerProp(default=15, class_inherit=[(Host, None)]),

        'perfdata_timeout':
            IntegerProp(default=5, class_inherit=[(Host, None), (Service, None)]),

        'obsess_over_services':
            BoolProp(default=False, class_inherit=[(Service, 'obsess_over')]),

        'ocsp_command':
            StringProp(default='', class_inherit=[(Service, None)]),

        'obsess_over_hosts':
            BoolProp(default=False, class_inherit=[(Host, 'obsess_over')]),

        'ochp_command':
            StringProp(default='', class_inherit=[(Host, None)]),

        'process_performance_data':
            BoolProp(default=True, class_inherit=[(Host, None), (Service, None)]),

        'host_perfdata_command':
            StringProp(default='', class_inherit=[(Host, 'perfdata_command')]),

        'service_perfdata_command':
            StringProp(default='', class_inherit=[(Service, 'perfdata_command')]),

        'host_perfdata_file':
            StringProp(default='', class_inherit=[(Host, 'perfdata_file')]),

        'service_perfdata_file':
            StringProp(default='', class_inherit=[(Service, 'perfdata_file')]),

        'host_perfdata_file_template':
            StringProp(default='/tmp/host.perf', class_inherit=[(Host, 'perfdata_file_template')]),

        'service_perfdata_file_template':
            StringProp(default='/tmp/host.perf',
                       class_inherit=[(Service, 'perfdata_file_template')]),

        'host_perfdata_file_mode':
            CharProp(default='a', class_inherit=[(Host, 'perfdata_file_mode')]),

        'service_perfdata_file_mode':
            CharProp(default='a', class_inherit=[(Service, 'perfdata_file_mode')]),

        'host_perfdata_file_processing_interval':
            IntegerProp(managed=False, default=15),

        'service_perfdata_file_processing_interval':
            IntegerProp(managed=False, default=15),

        'host_perfdata_file_processing_command':
            StringProp(managed=False,
                       default='',
                       class_inherit=[(Host, 'perfdata_file_processing_command')]),

        'service_perfdata_file_processing_command':
            StringProp(managed=False, default=None),

        'check_for_orphaned_services':
            BoolProp(default=True, class_inherit=[(Service, 'check_for_orphaned')]),

        'check_for_orphaned_hosts':
            BoolProp(default=True, class_inherit=[(Host, 'check_for_orphaned')]),

        'check_service_freshness':
            BoolProp(default=True, class_inherit=[(Service, 'global_check_freshness')]),

        'service_freshness_check_interval':
            IntegerProp(managed=False, default=60,
                        help='the freshness is checked every 10 seconds'),

        'check_host_freshness':
            BoolProp(default=True, class_inherit=[(Host, 'global_check_freshness')]),

        'host_freshness_check_interval':
            IntegerProp(managed=False, default=60,
                        help='the freshness is checked every 10 seconds'),

        'additional_freshness_latency':
            IntegerProp(default=15, class_inherit=[(Host, None), (Service, None)]),

        'enable_embedded_perl':
            BoolProp(managed=False,
                     default=True,
                     help='It will surely never be managed, '
                          'but it should not be useful with poller performances.'),
        'use_embedded_perl_implicitly':
            BoolProp(managed=False, default=False),

        'date_format':
            StringProp(managed=False, default=None),

        'use_timezone':
            StringProp(default='', class_inherit=[(Host, None), (Service, None), (Contact, None)]),

        'illegal_object_name_chars':
            StringProp(default="""`~!$%^&*"|'<>?,()=""",
                       class_inherit=[(Host, None), (Service, None),
                                      (Contact, None), (HostExtInfo, None)]),

        'illegal_macro_output_chars':
            StringProp(default=MacroResolver.illegal_macro_output_chars,
                       class_inherit=[(Host, None), (Service, None), (Contact, None)]),

        'use_regexp_matching':
            BoolProp(managed=False,
                     default=False,
                     help='If you go some host or service definition like prod*, '
                          'it will surely failed from now, sorry.'),
        'use_true_regexp_matching':
            BoolProp(managed=False, default=None),

        'admin_email':
            UnusedProp(text='sorry, not yet implemented.'),

        'admin_pager':
            UnusedProp(text='sorry, not yet implemented.'),

        'event_broker_options':
            UnusedProp(text='event broker are replaced by modules '
                            'with a real configuration template.'),
        'broker_module':
            StringProp(managed=False, default='',
                       help='define a module, and put it in the modules of the broker'),

        'debug_file':
            UnusedProp(text=None),

        'debug_level':
            UnusedProp(text=None),

        'debug_verbosity':
            UnusedProp(text=None),

        'max_debug_file_size':
            UnusedProp(text=None),

        'modified_attributes':
            IntegerProp(default=0),
        # '$USERn$: {'required':False, 'default':''} # Add at run in __init__

        # SHINKEN SPECIFIC
        'idontcareaboutsecurity':
            BoolProp(default=False),

        'daemon_enabled':
            BoolProp(default=True),  # Put to 0 to disable the arbiter to run

        'graceful_enabled':
            BoolProp(managed=False, default=False,
                     help='it is only for the .ini files of the other daemons'),

        'aggressive_memory_management':
            BoolProp(default=False),

        'daemon_thread_pool_size':
            IntegerProp(default=16),

        'flap_history':
            IntegerProp(default=20, class_inherit=[(Host, None), (Service, None)]),

        'max_plugins_output_length':
            IntegerProp(default=8192, class_inherit=[(Host, None), (Service, None)]),

        'no_event_handlers_during_downtimes':
            BoolProp(default=False, class_inherit=[(Host, None), (Service, None)]),

        # Interval between cleaning queues pass
        'cleaning_queues_interval':
            IntegerProp(default=900),

        # Enable or not the notice about old Nagios parameters
        'disable_old_nagios_parameters_whining':
            BoolProp(default=False),

        # Now for problem/impact states changes
        'enable_problem_impacts_states_change':
            BoolProp(default=False, class_inherit=[(Host, None), (Service, None)]),

        # Find again the problems and their impacts when the retention is loaded
        'enable_problem_impacts_states_reprocessing':
            BoolProp(default=False, class_inherit=[(Host, None), (Service, None)]),

        # More a running value in fact
        'resource_macros_names':
            ListProp(default=[]),

        'http_backend':
            StringProp(managed=False, default='auto', help='the HTTP server is always Cheroot'),

        # SSL PART
        # global boolean for know if we use ssl or not, see inherit_use_ssl()
        'use_ssl':
            BoolProp(default=False),
        # Empty: no authority, so the certificates are not verified
        'ca_cert':
            StringProp(default='/etc/shinken/certs/ca.pem'),

        'server_cert':
            StringProp(default='/etc/shinken/certs/server.cert'),

        'server_key':
            StringProp(default='/etc/shinken/certs/server.key'),

        'hard_ssl_name_check':
            BoolProp(managed=False, default=False,
                     help='it is set in the declaration of each daemon'),

        # Authentication between daemons: file of the shared secret (see
        # shinken/misc/sharedsecret.py for the files used when it is empty)
        'shared_secret_file':
            StringProp(default=''),

        # Accept the requests without the secret, only for the time of a migration
        'http_allow_unauthenticated':
            BoolProp(default=False),

        # Log format
        'human_timestamp_log':
            BoolProp(default=False),

        # Discovery part
        'strip_idname_fqdn':
            BoolProp(default=True),

        'runners_timeout':
            IntegerProp(default=3600),

        'pack_distribution_file':
            StringProp(managed=False, default='pack_distribution.dat'),

        # WEBUI part
        'webui_lock_file':
            StringProp(managed=False, default='webui.pid'),

        'webui_port':
            IntegerProp(managed=False, default=8080,
                        help='it is set in the module status-webui'),

        'webui_host':
            StringProp(managed=False, default='0.0.0.0',
                       help='it is set in the module status-webui'),

        # Large env tweacks
        'use_multiprocesses_serializer':
            UnusedProp(text='The configurations are always serialized by the arbiter itself, '
                            'which is faster.'),

        # Service that was stopped, and that had the metrics
        'api_key':
            UnusedProp(text=no_longer_shinken_io_txt),

        'secret':
            UnusedProp(text=no_longer_shinken_io_txt),

        'http_proxy':
            UnusedProp(text=no_longer_shinken_io_txt),

        # statsd server
        'statsd_host':
            StringProp(default='localhost',
                       class_inherit=[(SchedulerLink, None), (ReactionnerLink, None),
                                      (BrokerLink, None), (PollerLink, None),
                                      (ReceiverLink, None),  (ArbiterLink, None)]),
        'statsd_port':
            IntegerProp(default=8125,
                        class_inherit=[(SchedulerLink, None), (ReactionnerLink, None),
                                       (BrokerLink, None), (PollerLink, None),
                                       (ReceiverLink, None),  (ArbiterLink, None)]),
        'statsd_prefix': StringProp(default='shinken',
                                    class_inherit=[(SchedulerLink, None), (ReactionnerLink, None),
                                                   (BrokerLink, None), (PollerLink, None),
                                                   (ReceiverLink, None),  (ArbiterLink, None)]),
        'statsd_enabled': BoolProp(default=False,
                                   class_inherit=[(SchedulerLink, None), (ReactionnerLink, None),
                                                  (BrokerLink, None), (PollerLink, None),
                                                  (ReceiverLink, None),  (ArbiterLink, None)]),
        'statsd_interval':
            IntegerProp(default=5,
                        class_inherit=[(SchedulerLink, None), (ReactionnerLink, None),
                                       (BrokerLink, None), (PollerLink, None),
                                       (ReceiverLink, None),  (ArbiterLink, None)]),
        'statsd_types':
            StringProp(default=None,
                       class_inherit=[(SchedulerLink, None), (ReactionnerLink, None),
                                      (BrokerLink, None), (PollerLink, None),
                                      (ReceiverLink, None),  (ArbiterLink, None)]),
        'statsd_pattern':
            StringProp(default=None,
                       class_inherit=[(SchedulerLink, None), (ReactionnerLink, None),
                                      (BrokerLink, None), (PollerLink, None),
                                      (ReceiverLink, None),  (ArbiterLink, None)]),
    }

    macros = {
        'PREFIX':               'prefix',
        'MAINCONFIGFILE':       '',
        'STATUSDATAFILE':       '',
        'COMMENTDATAFILE':      '',
        'DOWNTIMEDATAFILE':     '',
        'RETENTIONDATAFILE':    '',
        'OBJECTCACHEFILE':      '',
        'TEMPFILE':             '',
        'TEMPPATH':             '',
        'LOGFILE':              '',
        'RESOURCEFILE':         '',
        'COMMANDFILE':          'command_file',
        'HOSTPERFDATAFILE':     '',
        'SERVICEPERFDATAFILE':  '',
        'ADMINEMAIL':           '',
        'ADMINPAGER':           ''
        # 'USERn': '$USERn$' # Add at run time
    }

    # We create dict of objects
    # Type: 'name in objects': {Class of object, Class of objects,
    # 'property for self for the objects(config)'
    types_creations = {
        'timeperiod':
            (Timeperiod, Timeperiods, 'timeperiods', True),
        'service':
            (Service, Services, 'services', False),
        'servicegroup':
            (Servicegroup, Servicegroups, 'servicegroups', True),
        'command':
            (Command, Commands, 'commands', True),
        'host':
            (Host, Hosts, 'hosts', True),
        'hostgroup':
            (Hostgroup, Hostgroups, 'hostgroups', True),
        'contact':
            (Contact, Contacts, 'contacts', True),
        'contactgroup':
            (Contactgroup, Contactgroups, 'contactgroups', True),
        'notificationway':
            (NotificationWay, NotificationWays, 'notificationways', True),
        'checkmodulation':
            (CheckModulation, CheckModulations, 'checkmodulations', True),
        'macromodulation':
            (MacroModulation, MacroModulations, 'macromodulations', True),
        'servicedependency':
            (Servicedependency, Servicedependencies, 'servicedependencies', True),
        'hostdependency':
            (Hostdependency, Hostdependencies, 'hostdependencies', True),
        'arbiter':
            (ArbiterLink, ArbiterLinks, 'arbiters', True),
        'scheduler':
            (SchedulerLink, SchedulerLinks, 'schedulers', True),
        'reactionner':
            (ReactionnerLink, ReactionnerLinks, 'reactionners', True),
        'broker':
            (BrokerLink, BrokerLinks, 'brokers', True),
        'receiver':
            (ReceiverLink, ReceiverLinks, 'receivers', True),
        'poller':
            (PollerLink, PollerLinks, 'pollers', True),
        'realm':
            (Realm, Realms, 'realms', True),
        'module':
            (Module, Modules, 'modules', True),
        'resultmodulation':
            (Resultmodulation, Resultmodulations, 'resultmodulations', True),
        'businessimpactmodulation':
            (Businessimpactmodulation, Businessimpactmodulations,
             'businessimpactmodulations', True),
        'escalation':
            (Escalation, Escalations, 'escalations', True),
        'serviceescalation':
            (Serviceescalation, Serviceescalations, 'serviceescalations', False),
        'hostescalation':
            (Hostescalation, Hostescalations, 'hostescalations', False),
        'discoveryrule':
            (Discoveryrule, Discoveryrules, 'discoveryrules', True),
        'discoveryrun':
            (Discoveryrun, Discoveryruns, 'discoveryruns', True),
        'hostextinfo':
            (HostExtInfo, HostsExtInfo, 'hostsextinfo', True),
        'serviceextinfo':
            (ServiceExtInfo, ServicesExtInfo, 'servicesextinfo', False),
    }

    # This tab is used to transform old parameters name into new ones
    # so from Nagios2 format, to Nagios3 ones
    old_properties = {
        'nagios_user':  'shinken_user',
        'nagios_group': 'shinken_group',
        'modulesdir': 'modules_dir',
    }

    read_config_silent = 0

    early_created_types = ['arbiter', 'module']

    configuration_types = ['void', 'timeperiod', 'command', 'contactgroup', 'hostgroup',
                           'contact', 'notificationway', 'checkmodulation',
                           'macromodulation', 'host', 'service', 'servicegroup',
                           'servicedependency', 'hostdependency', 'arbiter', 'scheduler',
                           'reactionner', 'broker', 'receiver', 'poller', 'realm', 'module',
                           'resultmodulation', 'escalation', 'serviceescalation', 'hostescalation',
                           'discoveryrun', 'discoveryrule', 'businessimpactmodulation',
                           'hostextinfo', 'serviceextinfo']


    def __init__(self):
        self.params = {}
        self.resource_macros_names = []
        # By default the conf is correct
        self.conf_is_correct = True
        # We tag the conf with a magic_hash, a random value to
        # idify this conf
        random.seed(time.time())
        self.magic_hash = random.randint(1, 100000)
        self.configuration_errors = []
        self.configuration_warnings = []
        self.triggers_dirs = []
        self.triggers = Triggers({})
        self.packs_dirs = []
        self.packs = Packs({})
        # Where each line that sets a parameter comes from, for the error messages
        self.params_sources = {}
        # The objects are created before the default values are set
        self.conflict_policy = self.properties['conflict_policy'].default

    def get_name(self):
        return 'global configuration file'

    # We've got macro in the resource file and we want
    # to update our MACRO dict with it
    def fill_resource_macros_names_macros(self):
        """ fill the macro dict will all value
        from self.resource_macros_names"""
        properties = self.__class__.properties
        macros = self.__class__.macros
        for macro_name in self.resource_macros_names:
            properties['$' + macro_name + '$'] = StringProp(default='')
            macros[macro_name] = '$' + macro_name + '$'

    def clean_params(self, params):
        clean_p = {}
        for elt in params:
            elts = elt.split('=', 1)
            if len(elts) == 1:  # error, there is no = !
                self.conf_is_correct = False
                logger.error("[config] the parameter %s is malformed! (no = sign)%s", elts[0],
                             self.params_sources.get(elt, ''))
            elif elts[1] == '' and elts[0] not in ('illegal_macro_output_chars', 'ca_cert'):
                self.conf_is_correct = False
                logger.error("[config] the parameter %s is malformed! (no value after =)%s",
                             elts[0], self.params_sources.get(elt, ''))
            else:
                clean_p[elts[0]] = elts[1]

        return clean_p


    def load_params(self, params):
        clean_params = self.clean_params(params)
        # Remember which parameters the administrator actually wrote, so the
        # "useless/unmanaged parameter" notices only mention those.
        explicit = getattr(self, '_explicit_params', None)
        if explicit is None:
            explicit = self._explicit_params = set()
        explicit.update(clean_params)

        for key, value in clean_params.items():
            try:
                if key in self.properties:
                    val = self.properties[key].pythonize(clean_params[key])
                elif key in self.running_properties:
                    logger.warning("using a the running property %s in a config file", key)
                    val = self.running_properties[key].pythonize(clean_params[key])
                elif key.startswith('$') or key in ['cfg_file', 'cfg_dir']:
                    # it's a macro or a useless now param, we don't touch this
                    val = value
                else:
                    logger.warning("Guessing the property %s type because it is not in "
                                   "%s object properties", key, self.__class__.__name__)
                    val = ToGuessProp.pythonize(clean_params[key])
            except (PythonizeError, ValueError, TypeError) as exp:
                # Keep the default value, so all the errors are shown in one time
                self.conf_is_correct = False
                logger.error("[config] invalid value '%s' for the parameter %s%s: %s", value, key,
                             self.params_sources.get('%s=%s' % (key, value), ''), exp)
                continue

            setattr(self, key, val)
            # Maybe it's a variable as $USER$ or $ANOTHERVATRIABLE$
            # so look at the first character. If it's a $, it's a variable
            # and if it's end like it too
            if key[0] == '$' and key[-1] == '$':
                macro_name = key[1:-1]
                self.resource_macros_names.append(macro_name)

        # Change Nagios2 names to Nagios3 ones (before using them)
        self.old_properties_names_to_new()

    def _cut_line(self, line):
        # punct = '"#$%&\'()*+/<=>?@[\\]^`{|}~'
        tmp = re.split("[" + string.whitespace + "]+", line, maxsplit=1)
        r = [elt for elt in tmp if elt != '']
        return r

    def on_unread_dir(self, named):
        """Return the ``onerror`` of ``os.walk()``, that ignores what it cannot read.

        It makes the configuration incorrect for the directory that the configuration names,
        as for a file. Another one is only a warning: it may hold hosts, but it may also be
        the lost+found of a mount point.

        :param str named: directory given to ``os.walk()``
        """
        def report(exp):
            if exp.filename == named:
                logger.error("Cannot open config dir '%s' for reading: %s", named, exp.strerror)
                self.conf_is_correct = False
            else:
                logger.warning("The directory '%s' is ignored, with what it holds: %s",
                               exp.filename, exp.strerror)
        return report

    def read_config(self, files):
        """Read the main configuration files and the files they include.

        ``cfg_file``, ``resource_file`` and ``cfg_dir`` (``*.cfg`` files) are
        followed. Files are decoded as UTF-8, with a latin-1 fallback (see
        :func:`shinken.util.read_text_file`). A file that cannot be read is
        logged with its name and makes the configuration incorrect. For the
        directories, see :meth:`on_unread_dir`.

        :param list files: paths of the main configuration files
        :return: the concatenated content, each file preceded by an
            ``# IMPORTEDFROM=<path>`` marker. When a file goes on after an included
            one, the marker is followed by ``# IMPORTEDLINE=<last line read>``
        :rtype: str
        """
        res = StringIO()
        # After an included file, for the lines that follow in the main one
        back_to_file = os.linesep.join(['', '# IMPORTEDFROM=%s', '# IMPORTEDLINE=%d', ''])

        for file in files:
            # We add a \n (or \r\n) to be sure config files are separated
            # if the previous does not finish with a line return
            res.write(os.linesep)
            res.write('# IMPORTEDFROM=%s' % (file) + os.linesep)
            if self.read_config_silent == 0:
                logger.info("[config] opening '%s' configuration file", file)
            try:
                buf = read_text_file(file).splitlines(True)
                self.config_base_dir = os.path.dirname(file)
            except (IOError, OSError) as exp:
                logger.error("[config] cannot open config file '%s' for reading: %s", file, exp)
                # The configuration is invalid because we have a bad file!
                self.conf_is_correct = False
                continue

            for (line_nb, line) in enumerate(buf, 1):
                line = string_decode(line)
                res.write(line)
                if line.endswith('\n'):
                    line = line[:-1]
                line = line.strip()
                # Without =, it is reported with the other malformed parameters
                if re.search("^(cfg_file|resource_file).*=", line):
                    elts = line.split('=', 1)
                    if os.path.isabs(elts[1]):
                        cfg_file_name = elts[1]
                    else:
                        cfg_file_name = os.path.join(self.config_base_dir, elts[1])
                    cfg_file_name = cfg_file_name.strip()
                    try:
                        txt = read_text_file(cfg_file_name)
                        if self.read_config_silent == 0:
                            logger.info("Processing object config file '%s'", cfg_file_name)
                        res.write(os.linesep + '# IMPORTEDFROM=%s' % (cfg_file_name) + os.linesep)
                        res.write(txt)
                        # Be sure to add a line return so we won't mix files
                        res.write(os.linesep)
                    except (IOError, OSError) as exp:
                        logger.error("Cannot open config file '%s' for reading: %s",
                                     cfg_file_name, exp)
                        # The configuration is invalid because we have a bad file!
                        self.conf_is_correct = False
                    res.write(back_to_file % (file, line_nb))
                elif re.search("^cfg_dir.*=", line):
                    elts = line.split('=', 1)
                    if os.path.isabs(elts[1]):
                        cfg_dir_name = elts[1]
                    else:
                        cfg_dir_name = os.path.join(self.config_base_dir, elts[1])
                    # Look for .pack file into it :)
                    self.packs_dirs.append(cfg_dir_name)

                    # Now walk for it. Always in the same order: when an object is
                    # defined twice, the last definition is used
                    for root, dirs, cfg_files in os.walk(cfg_dir_name, followlinks=True,
                                                         onerror=self.on_unread_dir(cfg_dir_name)):
                        dirs.sort()
                        for cfg_file in sorted(cfg_files):
                            if re.search(r"\.cfg$", cfg_file):
                                if self.read_config_silent == 0:
                                    logger.info("Processing object config file '%s'",
                                                os.path.join(root, cfg_file))
                                try:
                                    txt = read_text_file(os.path.join(root, cfg_file))
                                    res.write(os.linesep + '# IMPORTEDFROM=%s' %
                                              (os.path.join(root, cfg_file)) + os.linesep)
                                    res.write(txt)
                                    # Be sure to separate files data
                                    res.write(os.linesep)
                                except (IOError, OSError) as exp:
                                    logger.error("Cannot open config file '%s' for reading: %s",
                                                 os.path.join(root, cfg_file), exp)
                                    # The configuration is invalid
                                    # because we have a bad file!
                                    self.conf_is_correct = False
                    res.write(back_to_file % (file, line_nb))
                elif re.search("^triggers_dir.*=", line):
                    elts = line.split('=', 1)
                    if os.path.isabs(elts[1]):
                        trig_dir_name = elts[1]
                    else:
                        trig_dir_name = os.path.join(self.config_base_dir, elts[1])
                    # Ok, look if it's really a directory
                    if not os.path.isdir(trig_dir_name):
                        logger.error("Cannot open triggers dir '%s' for reading", trig_dir_name)
                        self.conf_is_correct = False
                        continue
                    # Ok it's a valid one, I keep it
                    self.triggers_dirs.append(trig_dir_name)

        config = res.getvalue()
        res.close()
        return config

#        self.read_config_buf(res)

    def read_config_buf(self, buf):
        params = []
        objectscfg = {}
        types = self.__class__.configuration_types
        for t in types:
            objectscfg[t] = []

        tmp = []
        tmp_type = 'void'
        in_define = False
        almost_in_define = False
        continuation_line = False
        tmp_line = ''
        lines = buf.split('\n')
        line_nb = 0  # Keep the line number for the file path
        filefrom = 'unknown'
        for line in lines:
            if line.startswith("# IMPORTEDFROM="):
                filefrom = line.split('=', 1)[1]
                line_nb = 0  # reset the line number too
                continue
            if line.startswith("# IMPORTEDLINE="):
                line_nb = int(line.split('=', 1)[1])
                continue

            line_nb += 1
            # Remove comments
            line = split_semicolon(line)[0].strip()

            # A backslash means, there is more to come (the line is already stripped)
            if line.endswith('\\'):
                continuation_line = True
                line = line[:-1]
                line = re.sub(r"^\s+", " ", line)
                tmp_line += line
                continue
            elif continuation_line:
                # Now the continuation line is complete
                line = re.sub(r"^\s+", "", line)
                line = tmp_line + line
                tmp_line = ''
                continuation_line = False
            # } alone in a line means stop the object reading
            if re.search(r"^\s*}\s*$", line) is not None:
                in_define = False

            # { alone in a line can mean start object reading
            if re.search(r"^\s*\{\s*$", line) is not None and almost_in_define:
                almost_in_define = False
                in_define = True
                continue

            if re.search(r"^\s*#|^\s*$|^\s*}", line) is not None:
                pass
            # A define must be catch and the type save
            # The old entry must be save before
            elif re.search("^define", line) is not None:
                if re.search(r".*\{.*$", line) is not None:
                    in_define = True
                else:
                    almost_in_define = True

                if tmp_type not in objectscfg:
                    objectscfg[tmp_type] = []
                objectscfg[tmp_type].append(tmp)
                tmp = []
                tmp.append("imported_from " + filefrom + ':%d' % line_nb)
                # Get new type
                elts = re.split(r'\s', line)
                # Maybe there was space before and after the type
                # so we must get all and strip it
                tmp_type = ' '.join(elts[1:]).strip()
                tmp_type = tmp_type.split('{')[0].strip()
                if tmp_type not in types:
                    logger.warning("[config] unknown type of object '%s' in %s:%d, it is ignored",
                                   tmp_type, filefrom, line_nb)
            else:
                if in_define:
                    tmp.append(line)
                else:
                    params.append(line)
                    self.params_sources[line] = " in %s:%d" % (filefrom, line_nb)

        # Maybe the type of the last element is unknown, declare it
        if tmp_type not in objectscfg:
            objectscfg[tmp_type] = []


        objectscfg[tmp_type].append(tmp)
        objects = {}

        # print "Params", params
        self.load_params(params)
        # And then update our MACRO dict
        self.fill_resource_macros_names_macros()

        for type in objectscfg:
            objects[type] = []
            for items in objectscfg[type]:
                tmp = {}
                for line in items:
                    elts = self._cut_line(line)
                    if elts == []:
                        continue
                    prop = elts[0]
                    if prop not in tmp:
                        tmp[prop] = []
                    value = ' '.join(elts[1:])
                    tmp[prop].append(value)
                if tmp != {}:
                    objects[type].append(tmp)

        return objects

    # We need to have some ghost objects like
    # the check_command bp_rule for business
    # correlator rules
    def add_ghost_objects(self, raw_objects):
        bp_rule = {'command_name': 'bp_rule', 'command_line': 'bp_rule'}
        raw_objects['command'].append(bp_rule)
        host_up = {'command_name': '_internal_host_up', 'command_line': '_internal_host_up'}
        raw_objects['command'].append(host_up)
        # Does nothing: for the passive services, old packs use it
        echo_obj = {'command_name': '_echo', 'command_line': '_echo'}
        raw_objects['command'].append(echo_obj)


    # We've got raw objects in string, now create real Instances
    def create_objects(self, raw_objects):
        """ Create real 'object' from dicts of prop/value """
        types_creations = self.__class__.types_creations

        # some types are already created in this time
        early_created_types = self.__class__.early_created_types

        # Before really create the objects, we add
        # ghost ones like the bp_rule for correlation
        self.add_ghost_objects(raw_objects)

        for t in types_creations:
            if t not in early_created_types:
                self.create_objects_for_type(raw_objects, t)


    def create_objects_for_type(self, raw_objects, type):
        types_creations = self.__class__.types_creations
        t = type
        # Ex: the above code do for timeperiods:
        # timeperiods = []
        # for timeperiodcfg in objects['timeperiod']:
        #    t = Timeperiod(timeperiodcfg)
        #    t.clean()
        #    timeperiods.append(t)
        # self.timeperiods = Timeperiods(timeperiods)

        (cls, clss, prop, initial_index) = types_creations[t]
        # List where we put objects
        lst = []
        for obj_cfg in raw_objects[t]:
            # We create the object
            o = cls(obj_cfg)
            # Change Nagios2 names to Nagios3 ones (before using them)
            o.old_properties_names_to_new()
            # A dependency has no name, and a service no single one: they are
            # checked later
            name_property = getattr(clss, 'name_property', '')
            if initial_index and name_property and not o.is_tpl() and \
                    not getattr(o, name_property, ''):
                # The alias of a contact can be its name
                if t == 'contact' and getattr(o, 'alias', ''):
                    o.contact_name = o.alias
                else:
                    self.report_nameless(o, name_property)
                    continue
            lst.append(o)
        # we create the objects Class and we set it in prop
        setattr(self, prop, clss(lst, initial_index, self.conflict_policy))


    def report_nameless(self, item, name_property):
        """Report an object defined without its name.

        Nothing can use it, and the code that looks for its name would fail: it
        is ignored.
        """
        mesg = "a %s has been defined without %s in %s" % \
               (item.my_type, name_property, getattr(item, 'imported_from', 'unknown'))
        # It was never an error for these ones
        if item.my_type in ('hostextinfo', 'module', 'timeperiod'):
            logger.warning("[config] %s, it is ignored", mesg)
        else:
            self.conf_is_correct = False
            logger.error("[config] %s", mesg)


    # Here arbiter and modules objects should be prepare and link
    # before all others types
    def early_arbiter_linking(self):
        """ Prepare the arbiter for early operations """

        if len(self.arbiters) == 0:
            logger.warning("There is no arbiter, I add one in localhost:7770")
            a = ArbiterLink({'arbiter_name': 'Default-Arbiter',
                             'host_name': socket.gethostname(),
                             'address': 'localhost', 'port': '7770',
                             'spare': '0'})
            self.arbiters = ArbiterLinks([a])

        # Should look at hacking command_file module first
        self.hack_old_nagios_parameters_for_arbiter()

        # First fill default
        self.inherit_use_ssl(self.arbiters)
        self.arbiters.fill_default()
        self.modules.fill_default()


        # print "****************** Linkify ******************"
        self.arbiters.linkify(self.modules)
        self.modules.linkify()

    # The other daemons use SSL like the arbiter, unless their own definition tells something else
    def inherit_use_ssl(self, links):
        for link in links:
            if not hasattr(link, 'use_ssl'):
                link.use_ssl = getattr(self, 'use_ssl', False)

    # We will load all triggers .trig files from all triggers_dir
    def load_triggers(self):
        for p in self.triggers_dirs:
            self.triggers.load_file(p, self.on_unread_dir(p))

    # We will load all packs .pack files from all packs_dirs. They are the cfg_dir:
    # read_config() has already reported what cannot be read
    def load_packs(self):
        for p in self.packs_dirs:
            self.packs.load_file(p)

    # We use linkify to make the config more efficient: elements will be
    # linked, like pointers. For example, a host will have it's service,
    # and contacts directly in it's properties
    # REMEMBER: linkify AFTER explode...
    def linkify(self):
        """ Make 'links' between elements, like a host got a services list
        with all it's services in it """

        self.services.optimize_service_search(self.hosts)

        # First linkify myself like for some global commands
        for prop in ('ocsp_command', 'ochp_command', 'host_perfdata_command',
                     'service_perfdata_command', 'global_host_event_handler',
                     'global_service_event_handler'):
            self.linkify_one_command_with_commands(self.commands, prop)
            self.ignore_unknown_command(prop)

        # print "Hosts"
        # link hosts with timeperiods and commands
        self.hosts.linkify(self.timeperiods, self.commands,
                           self.contacts, self.realms,
                           self.resultmodulations, self.businessimpactmodulations,
                           self.escalations, self.hostgroups,
                           self.triggers, self.checkmodulations,
                           self.macromodulations
                           )

        self.hostsextinfo.merge(self.hosts)

        # Do the simplify AFTER explode groups
        # print "Hostgroups"
        # link hostgroups with hosts
        self.hostgroups.linkify(self.hosts, self.realms)

        # print "Services"
        # link services with other objects
        self.services.linkify(self.hosts, self.commands,
                              self.timeperiods, self.contacts,
                              self.resultmodulations, self.businessimpactmodulations,
                              self.escalations, self.servicegroups,
                              self.triggers, self.checkmodulations,
                              self.macromodulations
                              )

        self.servicesextinfo.merge(self.services)

        # print "Service groups"
        # link servicegroups members with services
        self.servicegroups.linkify(self.hosts, self.services)

        # link notificationways with timeperiods and commands
        self.notificationways.linkify(self.timeperiods, self.commands)

        # link notificationways with timeperiods and commands
        self.checkmodulations.linkify(self.timeperiods, self.commands)

        # Link with timeperiods
        self.macromodulations.linkify(self.timeperiods)

        # print "Contactgroups"
        # link contacgroups with contacts
        self.contactgroups.linkify(self.contacts)

        # print "Contacts"
        # link contacts with timeperiods and commands
        self.contacts.linkify(self.timeperiods, self.commands,
                              self.notificationways)

        # print "Timeperiods"
        # link timeperiods with timeperiods (exclude part)
        self.timeperiods.linkify()

        # print "Servicedependency"
        self.servicedependencies.linkify(self.hosts, self.services,
                                         self.timeperiods)

        # print "Hostdependency"
        self.hostdependencies.linkify(self.hosts, self.timeperiods)
        # print "Resultmodulations"
        self.resultmodulations.linkify(self.timeperiods)

        self.businessimpactmodulations.linkify(self.timeperiods)

        # print "Escalations"
        self.escalations.linkify(self.timeperiods, self.contacts,
                                 self.services, self.hosts)

        # Link discovery commands
        self.discoveryruns.linkify(self.commands)

        # print "Realms"
        self.realms.linkify()

        # print "Schedulers and satellites"
        # Link all links with realms
        # self.arbiters.linkify(self.modules)
        self.schedulers.linkify(self.realms, self.modules)
        self.brokers.linkify(self.realms, self.modules)
        self.receivers.linkify(self.realms, self.modules)
        self.reactionners.linkify(self.realms, self.modules)
        self.pollers.linkify(self.realms, self.modules)

        # Ok, now update all realms with backlinks of
        # satellites
        self.realms.prepare_for_satellites_conf()

    # Removes service exceptions based on host configuration
    def remove_exclusions(self):
        return self.services.remove_exclusions(self.hosts)

    def set_initial_state(self):
        """
        Sets services and hosts initial states.
        """
        self.hosts.set_initial_state()
        self.services.set_initial_state()

    # Some elements are maybe set as wrong after a is_correct, so clean them
    # if possible
    def clean(self):
        self.services.clean()

    # In the scheduler we need to relink the commandCall with
    # the real commands
    def late_linkify(self):
        props = ['ocsp_command', 'ochp_command',
                 'service_perfdata_command', 'host_perfdata_command',
                 'global_host_event_handler', 'global_service_event_handler']
        for prop in props:
            cc = getattr(self, prop, None)
            if cc:
                cc.late_linkify_with_command(self.commands)

        # But also other objects like hosts and services
        self.hosts.late_linkify_h_by_commands(self.commands)
        self.services.late_linkify_s_by_commands(self.commands)
        self.contacts.late_linkify_c_by_commands(self.commands)
        # The hosts and the services share the check modulations
        self.checkmodulations.late_linkify_cw_by_commands(self.commands)


    # Some properties are dangerous to be send like that
    # like realms linked in hosts. Realms are too big to send (too linked)
    # We are also pre-serializing the confs so the sending phase will
    # be quicker.
    def prepare_for_sending(self):
        # Preparing hosts and hostgroups for sending. Some properties
        # should be "flatten" before sent, like .realm object that should
        # be changed into names
        self.hosts.prepare_for_sending()
        self.hostgroups.prepare_for_sending()
        t1 = time.time()
        logger.info('[Arbiter] Serializing the configurations...')

        for r in self.realms:
            for (i, conf) in r.confs.items():
                # Remember to protect the local conf hostgroups too!
                conf.hostgroups.prepare_for_sending()
                logger.debug('[%s] Serializing the configuration %d', r.get_name(), i)
                t0 = time.time()
                r.serialized_confs[i] = pickle.dumps(conf, CONF_PICKLE_PROTOCOL)
                logger.debug("[config] time to serialize the conf %s:%s is %s (size:%s)",
                             r.get_name(), i, time.time() - t0, len(r.serialized_confs[i]))
                logger.debug("PICKLE LEN : %d", len(r.serialized_confs[i]))
        # Now pickle the whole conf, for easy and quick spare send
        t0 = time.time()
        whole_conf_pack = pickle.dumps(self, CONF_PICKLE_PROTOCOL)
        logger.debug("[config] time to serialize the global conf : %s (size:%s)",
                     time.time() - t0, len(whole_conf_pack))
        self.whole_conf_pack = whole_conf_pack
        logger.debug("[config]serializing total: %s" % (time.time() - t1))


    # It's used to warn about useless parameter and print why it's not use.
    def notice_about_useless_parameters(self):
        if not self.disable_old_nagios_parameters_whining:
            properties = self.__class__.properties
            explicit = getattr(self, '_explicit_params', set())
            for prop, entry in properties.items():
                if isinstance(entry, UnusedProp) and prop in explicit:
                    logger.warning("The parameter %s is useless and can be removed "
                                   "from the configuration (Reason: %s)", prop, entry.text)


    # It's used to raise warning if the user got parameter
    # that we do not manage from now
    def warn_about_unmanaged_parameters(self):
        properties = self.__class__.properties
        unmanaged = []
        for prop, entry in properties.items():
            if not entry.managed and prop in getattr(self, '_explicit_params', set()):
                if entry.help:
                    s = "%s: %s" % (prop, entry.help)
                else:
                    s = prop
                unmanaged.append(s)
        if len(unmanaged) != 0:
            mailing_list_uri = "https://lists.sourceforge.net/lists/listinfo/shinken-devel"
            logger.warning("The following parameter(s) are not currently managed.")

            for s in unmanaged:
                logger.warning(s)

            logger.warning("Unmanaged configuration statement, do you really need it?"
                           "Ask for it on the developer mailinglist %s or submit a pull "
                           "request on the Shinken github ", mailing_list_uri)


    def warn_about_unmanaged_directives(self):
        """Warn about the directives of the objects that ask for what Shinken does not do.

        The usual values give no warning: the configurations of Nagios often have these
        directives everywhere, with what Shinken always does.
        """
        for objects in (self.hosts, self.services, self.contacts, self.pollers,
                        self.reactionners):
            for prop, entry in objects.inner_class.properties.items():
                if entry.managed:
                    continue
                users = [obj for obj in objects
                         if getattr(obj, prop, entry.default) != entry.default]
                if users:
                    logger.warning("The directive %s is not managed, %s. But %d %s(s) want "
                                   "something else, like '%s'%s", prop, entry.help, len(users),
                                   users[0].my_type, users[0].get_name(),
                                   objects.get_source(users[0]))


    # Overrides specific instances properties
    def override_properties(self):
        self.services.override_properties(self.hosts)


    # Use to fill groups values on hosts and create new services
    # (for host group ones)
    def explode(self):
        # first elements, after groups
        # print "Contacts"
        self.contacts.explode(self.contactgroups, self.notificationways)
        # print "Contactgroups"
        self.contactgroups.explode()

        # print "Hosts"
        self.hosts.explode(self.hostgroups, self.contactgroups, self.triggers)

        # print "Hostgroups"
        self.hostgroups.explode()

        # print "Services"
        # print "Initially got nb of services: %d" % len(self.services.items)
        self.services.explode(self.hosts, self.hostgroups, self.contactgroups,
                              self.servicegroups, self.servicedependencies,
                              self.triggers)
        # print "finally got nb of services: %d" % len(self.services.items)
        # print "Servicegroups"
        self.servicegroups.explode()

        # print "Timeperiods"
        self.timeperiods.explode()

        self.hostdependencies.explode(self.hostgroups)

        # print "Servicedependency"
        self.servicedependencies.explode(self.hostgroups)

        # Serviceescalations hostescalations will create new escalations
        self.serviceescalations.explode(self.escalations)
        self.hostescalations.explode(self.escalations)
        self.escalations.explode(self.hosts, self.hostgroups,
                                 self.contactgroups)


    # Dependencies are important for scheduling
    # This function create dependencies linked between elements.
    def apply_dependencies(self):
        self.hosts.apply_dependencies()
        self.services.apply_dependencies()


    # Use to apply inheritance (template and implicit ones)
    # So elements will have their configured properties
    def apply_inheritance(self):
        # inheritance properties by template
        # print "Hosts"
        self.hosts.apply_inheritance()
        # print "Contacts"
        self.contacts.apply_inheritance()
        # print "Services"
        self.services.apply_inheritance()
        # print "Servicedependencies"
        self.servicedependencies.apply_inheritance()
        # print "Hostdependencies"
        self.hostdependencies.apply_inheritance()
        # Also timeperiods
        self.timeperiods.apply_inheritance()
        # Also "Hostextinfo"
        self.hostsextinfo.apply_inheritance()
        # Also "Serviceextinfo"
        self.servicesextinfo.apply_inheritance()

        # Now escalations too
        self.serviceescalations.apply_inheritance()
        self.hostescalations.apply_inheritance()
        self.escalations.apply_inheritance()


    # Use to apply implicit inheritance
    def apply_implicit_inheritance(self):
        # print "Services"
        self.services.apply_implicit_inheritance(self.hosts)


    # will fill properties for elements so they will have all theirs properties
    def fill_default(self):
        # Fill default for config (self)
        super(Config, self).fill_default()
        self.hosts.fill_default()
        self.hostgroups.fill_default()
        self.contacts.fill_default()
        self.contactgroups.fill_default()
        self.notificationways.fill_default()
        self.checkmodulations.fill_default()
        self.macromodulations.fill_default()
        self.services.fill_default()
        self.servicegroups.fill_default()
        self.resultmodulations.fill_default()
        self.businessimpactmodulations.fill_default()
        self.hostsextinfo.fill_default()
        self.servicesextinfo.fill_default()

        # Now escalations
        self.escalations.fill_default()

        # Also fill default of host/servicedep objects
        self.servicedependencies.fill_default()
        self.hostdependencies.fill_default()

        # Discovery part
        self.discoveryrules.fill_default()
        self.discoveryruns.fill_default()

        # first we create missing sat, so no other sat will
        # be created after this point
        self.fill_default_satellites()
        # now we have all elements, we can create a default
        # realm if need and it will be tagged to sat that do
        # not have an realm
        self.fill_default_realm()
        self.realms.fill_default()  # also put default inside the realms themselves
        for links in (self.reactionners, self.pollers, self.brokers, self.receivers,
                      self.schedulers):
            self.inherit_use_ssl(links)
        self.reactionners.fill_default()
        self.pollers.fill_default()
        self.brokers.fill_default()
        self.receivers.fill_default()
        self.schedulers.fill_default()

        # The arbiters are already done.
        # self.arbiters.fill_default()

        # Now fill some fields we can predict (like address for hosts)
        self.fill_predictive_missing_parameters()


    # Here is a special functions to fill some special
    # properties that are not filled and should be like
    # address for host (if not set, put host_name)
    def fill_predictive_missing_parameters(self):
        self.hosts.fill_predictive_missing_parameters()


    # Will check if a realm is defined, if not
    # Create a new one (default) and tag everyone that do not have
    # a realm prop to be put in this realm
    def fill_default_realm(self):
        if len(self.realms) == 0:
            # Create a default realm with default value =1
            # so all hosts without realm will be link with it
            default = Realm({'realm_name': 'Default', 'default': '1'})
            self.realms = Realms([default])
            logger.warning("No realms defined, I add one at %s", default.get_name())
            lists = [self.pollers, self.brokers, self.reactionners, self.receivers, self.schedulers]
            for l in lists:
                for elt in l:
                    if not hasattr(elt, 'realm'):
                        elt.realm = 'Default'
                        logger.info("Tagging %s with realm %s", elt.get_name(), default.get_name())


    # If a satellite is missing, we add them in the localhost
    # with defaults values
    def fill_default_satellites(self):
        if len(self.schedulers) == 0:
            logger.warning("No scheduler defined, I add one at localhost:7768")
            s = SchedulerLink({'scheduler_name': 'Default-Scheduler',
                               'address': 'localhost', 'port': '7768'})
            self.schedulers = SchedulerLinks([s])
        if len(self.pollers) == 0:
            logger.warning("No poller defined, I add one at localhost:7771")
            p = PollerLink({'poller_name': 'Default-Poller',
                            'address': 'localhost', 'port': '7771'})
            self.pollers = PollerLinks([p])
        if len(self.reactionners) == 0:
            logger.warning("No reactionner defined, I add one at localhost:7769")
            r = ReactionnerLink({'reactionner_name': 'Default-Reactionner',
                                 'address': 'localhost', 'port': '7769'})
            self.reactionners = ReactionnerLinks([r])
        if len(self.brokers) == 0:
            logger.warning("No broker defined, I add one at localhost:7772")
            b = BrokerLink({'broker_name': 'Default-Broker',
                            'address': 'localhost', 'port': '7772',
                            'manage_arbiters': '1'})
            self.brokers = BrokerLinks([b])


    # Return if one broker got a module of type: mod_type
    def got_broker_module_type_defined(self, mod_type):
        for b in self.brokers:
            for m in b.modules:
                if hasattr(m, 'module_type') and m.module_type == mod_type:
                    return True
        return False


    # return if one scheduler got a module of type: mod_type
    def got_scheduler_module_type_defined(self, mod_type):
        for b in self.schedulers:
            for m in b.modules:
                if hasattr(m, 'module_type') and m.module_type == mod_type:
                    return True
        return False


    # return if one arbiter got a module of type: mod_type
    # but this time it's tricky: the python pass is not done!
    # so look with strings!
    def got_arbiter_module_type_defined(self, mod_type):
        for a in self.arbiters:
            # Do like the linkify will do after....
            for m in getattr(a, 'modules', []):
                # So look at what the arbiter try to call as module
                m = m.strip()
                # Ok, now look in modules...
                for mod in self.modules:
                    # try to see if this module is the good type
                    if getattr(mod, 'module_type', '').strip() == mod_type.strip():
                        # if so, the good name?
                        if getattr(mod, 'module_name', '').strip() == m:
                            return True
        return False


    # Will ask for each host/service if the
    # check_command is a bp rule. If so, it will create
    # a tree structures with the rules
    def create_business_rules(self):
        self.hosts.create_business_rules(self.hosts, self.services)
        self.services.create_business_rules(self.hosts, self.services)


    # Will fill dep list for business rules
    def create_business_rules_dependencies(self):
        self.hosts.create_business_rules_dependencies()
        self.services.create_business_rules_dependencies()


    # It's used to hack some old Nagios parameters like
    # log_file or status_file: if they are present in
    # the global configuration and there is no such modules
    # in a Broker, we create it on the fly for all Brokers
    def hack_old_nagios_parameters(self):
        """ Create some 'modules' from all nagios parameters if they are set and
        the modules are not created """
        # We list all modules we will add to brokers
        mod_to_add = []
        mod_to_add_to_schedulers = []


        # For status_dat
        if (hasattr(self, 'status_file') and
                self.status_file != '' and
                hasattr(self, 'object_cache_file')):
            # Ok, the user put such a value, we must look
            # if he forget to put a module for Brokers
            got_status_dat_module = self.got_broker_module_type_defined('status_dat')

            # We need to create the module on the fly?
            if not got_status_dat_module:
                data = {'object_cache_file': self.object_cache_file,
                        'status_file': self.status_file,
                        'module_name': 'Status-Dat-Autogenerated',
                        'module_type': 'status_dat'}
                mod = Module(data)
                mod.status_update_interval = getattr(self, 'status_update_interval', 15)
                mod_to_add.append(mod)

        # Now the log_file
        if hasattr(self, 'log_file') and self.log_file != '':
            # Ok, the user put such a value, we must look
            # if he forget to put a module for Brokers
            got_simple_log_module = self.got_broker_module_type_defined('simple_log')

            # We need to create the module on the fly?
            if not got_simple_log_module:
                data = {'module_type': 'simple_log', 'path': self.log_file,
                        'archive_path': self.log_archive_path,
                        'module_name': 'Simple-log-Autogenerated'}
                mod = Module(data)
                mod_to_add.append(mod)

        # Now the syslog facility
        if self.use_syslog:
            # Ok, the user want a syslog logging, why not after all
            got_syslog_module = self.got_broker_module_type_defined('syslog')

            # We need to create the module on the fly?
            if not got_syslog_module:
                data = {'module_type': 'syslog',
                        'module_name': 'Syslog-Autogenerated'}
                mod = Module(data)
                mod_to_add.append(mod)

        # Now the service_perfdata module
        if self.service_perfdata_file != '':
            # Ok, we've got a path for a service perfdata file
            got_service_perfdata_module = self.got_broker_module_type_defined('service_perfdata')

            # We need to create the module on the fly?
            if not got_service_perfdata_module:
                data = {'module_type': 'service_perfdata',
                        'module_name': 'Service-Perfdata-Autogenerated',
                        'path': self.service_perfdata_file,
                        'mode': self.service_perfdata_file_mode,
                        'template': self.service_perfdata_file_template}
                mod = Module(data)
                mod_to_add.append(mod)

        # Now the old retention file module
        if self.state_retention_file != '' and self.retention_update_interval != 0:
            # Ok, we've got a old retention file
            got_retention_file_module = \
                self.got_scheduler_module_type_defined('nagios_retention_file')

            # We need to create the module on the fly?
            if not got_retention_file_module:
                data = {'module_type': 'nagios_retention_file',
                        'module_name': 'Nagios-Retention-File-Autogenerated',
                        'path': self.state_retention_file}
                mod = Module(data)
                mod_to_add_to_schedulers.append(mod)

        # Now the host_perfdata module
        if self.host_perfdata_file != '':
            # Ok, we've got a path for a host perfdata file
            got_host_perfdata_module = self.got_broker_module_type_defined('host_perfdata')

            # We need to create the module on the fly?
            if not got_host_perfdata_module:
                data = {'module_type': 'host_perfdata',
                        'module_name': 'Host-Perfdata-Autogenerated',
                        'path': self.host_perfdata_file, 'mode': self.host_perfdata_file_mode,
                        'template': self.host_perfdata_file_template}
                mod = Module(data)
                mod_to_add.append(mod)


        # We add them to the brokers if we need it
        if mod_to_add != []:
            logger.warning("I autogenerated some Broker modules, please look at your configuration")
            for m in mod_to_add:
                logger.warning("The module %s is autogenerated", m.module_name)
                for b in self.brokers:
                    b.modules.append(m)

        # Then for schedulers
        if mod_to_add_to_schedulers != []:
            logger.warning("I autogenerated some Scheduler modules, "
                           "please look at your configuration")
            for m in mod_to_add_to_schedulers:
                logger.warning("The module %s is autogenerated", m.module_name)
                for b in self.schedulers:
                    b.modules.append(m)


    # It's used to hack some old Nagios parameters like
    # but for the arbiter, so very early in the run
    def hack_old_nagios_parameters_for_arbiter(self):
        """ Create some 'modules' from all nagios parameters if they are set and
        the modules are not created """
        # We list all modules we will add to arbiters
        mod_to_add = []

        # For command_file
        if getattr(self, 'command_file', '') != '':
            # Ok, the user put such a value, we must look
            # if he forget to put a module for arbiters
            got_named_pipe_module = self.got_arbiter_module_type_defined('named_pipe')

            # We need to create the module on the fly?
            if not got_named_pipe_module:
                data = {'command_file': self.command_file,
                        'module_name': 'NamedPipe-Autogenerated',
                        'module_type': 'named_pipe'}
                mod = Module(data)
                mod_to_add.append((mod, data))

        # We add them to the brokers if we need it
        if mod_to_add != []:
            logger.warning("I autogenerated some Arbiter modules, "
                           "please look at your configuration")
            for (mod, data) in mod_to_add:
                logger.warning("Module %s was autogenerated", data['module_name'])
                for a in self.arbiters:
                    a.modules = getattr(a, 'modules', []) + [data['module_name']]
                self.modules.add_item(mod)


    # Set our timezone value and give it too to unset satellites
    def propagate_timezone_option(self):
        if self.use_timezone != '':
            # first apply myself
            os.environ['TZ'] = self.use_timezone
            time.tzset()

            tab = [self.schedulers, self.pollers, self.brokers, self.receivers, self.reactionners]
            for t in tab:
                for s in t:
                    if s.use_timezone == 'NOTSET':
                        setattr(s, 'use_timezone', self.use_timezone)


    # Link templates with elements
    def linkify_templates(self):
        """ Like for normal object, we link templates with each others """
        self.hosts.linkify_templates()
        self.contacts.linkify_templates()
        self.services.linkify_templates()
        self.servicedependencies.linkify_templates()
        self.hostdependencies.linkify_templates()
        self.timeperiods.linkify_templates()
        self.hostsextinfo.linkify_templates()
        self.servicesextinfo.linkify_templates()
        self.escalations.linkify_templates()
        # But also old srv and host escalations
        self.serviceescalations.linkify_templates()
        self.hostescalations.linkify_templates()


    # Some parameters are just not managed like O*HP commands
    # and regexp capabilities
    # True: OK
    # False: error in conf
    def check_error_on_hard_unmanaged_parameters(self):
        r = True
        if self.use_regexp_matching:
            logger.error("use_regexp_matching parameter is not managed.")
            r &= False
        # if self.ochp_command != '':
        #      logger.error("ochp_command parameter is not managed.")
        #      r &= False
        # if self.ocsp_command != '':
        #      logger.error("ocsp_command parameter is not managed.")
        #      r &= False
        return r


    def check_modules_type(self):
        """Report the modules without module_type: a daemon cannot load them.

        It is only a warning when no daemon uses the module.

        :return: False if a daemon uses one of them
        """
        r = True
        used = set()
        to_see = [mod for links in (self.arbiters, self.schedulers, self.pollers,
                                    self.reactionners, self.brokers, self.receivers)
                  for link in links for mod in link.modules]
        while to_see:
            mod = to_see.pop()
            if mod.id not in used:
                used.add(mod.id)
                # The modules created from the old Nagios parameters have no such property
                to_see.extend(getattr(mod, 'modules', []))
        for mod in self.modules:
            if getattr(mod, 'module_type', ''):
                continue
            mesg = "the module '%s'%s has no module_type" % (mod.get_name(),
                                                             self.modules.get_source(mod))
            if mod.id in used:
                r = False
                logger.error("[config] %s", mesg)
            else:
                logger.warning("[config] %s. No daemon uses it", mesg)
        return r


    def warn_about_commands_tags(self):
        """Warn about the commands that no poller or no reactionner launches.

        The poller_tag of the hosts and of the services is already checked: this is about the
        ones of the commands, and about all the reactionner_tag. There is one warning for each
        tag.
        """
        tags = {'poller': {tag for link in self.pollers for tag in link.poller_tags},
                'reactionner': {tag for link in self.reactionners
                                for tag in link.reactionner_tags}}
        warned = set()

        def check(kind, command, user, user_tag='None'):
            tag = getattr(command, kind + '_tag', None)
            if tag is None or tag in tags[kind] or (kind, tag) in warned:
                return
            if kind == 'poller' and tag == user_tag:
                return
            warned.add((kind, tag))
            logger.warning("[config] the command '%s' of %s has the %s_tag %s but no %s got this "
                           "tag: it will never be launched", command.get_command_name(), user,
                           kind, tag, kind)

        for item in itertools.chain(self.hosts, self.services):
            user = "the %s '%s'" % (item.my_type, item.get_full_name())
            for prop in ('check_command', 'maintenance_check_command'):
                check('poller', getattr(item, prop, None), user, item.poller_tag)
            for modulation in item.checkmodulations:
                check('poller', getattr(modulation, 'check_command', None), user)
            for prop in ('event_handler', 'snapshot_command'):
                check('reactionner', getattr(item, prop, None), user)
        for contact in self.contacts:
            for way in contact.notificationways:
                for prop in ('host_notification_commands', 'service_notification_commands'):
                    for command in getattr(way, prop, []):
                        check('reactionner', command, "the contact '%s'" % contact.get_name())
        for prop in ('global_host_event_handler', 'global_service_event_handler',
                     'host_perfdata_command', 'service_perfdata_command'):
            check('reactionner', getattr(self, prop, None), prop)


    # check if elements are correct or not (fill with defaults, etc)
    # Warning: this function call be called from a Arbiter AND
    # from and scheduler. The first one got everything, the second
    # does not have the satellites.
    def is_correct(self):
        """ Check if all elements got a good configuration """
        logger.info('Running pre-flight check on configuration data...')
        r = self.conf_is_correct

        # Globally unmanaged parameters
        if self.read_config_silent == 0:
            logger.info('Checking global parameters...')
        if not self.check_error_on_hard_unmanaged_parameters():
            r = False
            logger.error("Check global parameters failed")
        if not self.illegal_macro_output_chars:
            logger.warning("illegal_macro_output_chars is void: the outputs of the plugins are "
                           "put unfiltered in the commands, and can run any program there")

        if self.conflict_policy not in ('loose', 'strict'):
            r = False
            logger.error("[config] conflict_policy must be loose or strict, not '%s'",
                         self.conflict_policy)

        for warning in self.configuration_warnings:
            logger.warning("[config] %s", warning)

        # These ones do not show the errors of their container below
        for container in (self.modules, self.timeperiods, self.triggers):
            for err in container.configuration_errors:
                r = False
                logger.error("[config] %s", err)
        for warning in self.modules.configuration_warnings:
            logger.warning("[config] %s", warning)
        if not self.check_modules_type():
            r = False

        for x in ('hosts', 'hostgroups', 'contacts', 'contactgroups', 'notificationways',
                  'escalations', 'services', 'servicegroups', 'timeperiods', 'commands',
                  'hostsextinfo', 'servicesextinfo', 'checkmodulations', 'macromodulations'):
            if self.read_config_silent == 0:
                logger.info('Checking %s...', x)

            cur = getattr(self, x)
            if not cur.is_correct():
                r = False
                logger.error("\t%s conf incorrect!!", x)
            if self.read_config_silent == 0:
                logger.info('\tChecked %d %s', len(cur), x)

        # Hosts got a special check for loops
        if not self.hosts.no_loop_in_parents("self", "parents"):
            r = False
            logger.error("Hosts: detected loop in parents ; conf incorrect")

        for x in ('servicedependencies', 'hostdependencies', 'realms', 'arbiters', 'schedulers',
                  'reactionners', 'pollers', 'brokers', 'receivers', 'resultmodulations',
                  'discoveryrules', 'discoveryruns', 'businessimpactmodulations'):
            try:
                cur = getattr(self, x)
            except AttributeError:
                continue
            if self.read_config_silent == 0:
                logger.info('Checking %s...', x)
            if not cur.is_correct():
                r = False
                logger.error("\t%s conf incorrect!!", x)
            if self.read_config_silent == 0:
                logger.info('\tChecked %d %s', len(cur), x)

        # Look that all scheduler got a broker that will take brok.
        # If there are no, raise an Error
        for s in self.schedulers:
            rea = s.realm
            if rea:
                if len(rea.potential_brokers) == 0:
                    logger.error("The scheduler %s got no broker in its realm or upper",
                                 s.get_name())
                    self.add_error("Error: the scheduler %s got no broker in its realm "
                                   "or upper" % s.get_name())
                    r = False

        # Check that for each poller_tag of a host, a poller exists with this tag
        # TODO: need to check that poller are in the good realm too
        hosts_tag = set()
        services_tag = set()
        pollers_tag = set()
        for h in self.hosts:
            hosts_tag.add(h.poller_tag)
        for s in self.services:
            services_tag.add(s.poller_tag)
        for p in self.pollers:
            for t in p.poller_tags:
                pollers_tag.add(t)
        if not hosts_tag.issubset(pollers_tag):
            for tag in hosts_tag.difference(pollers_tag):
                logger.error("Hosts exist with poller_tag %s but no poller got this tag", tag)
                self.add_error("Error: hosts exist with poller_tag %s but no poller "
                               "got this tag" % tag)
                r = False
        if not services_tag.issubset(pollers_tag):
            for tag in services_tag.difference(pollers_tag):
                logger.error("Services exist with poller_tag %s but no poller got this tag", tag)
                self.add_error("Error: services exist with poller_tag %s but no poller "
                               "got this tag" % tag)
                r = False
        self.warn_about_commands_tags()


        # Check that all hosts involved in business_rules are from the same realm
        for l in [self.services, self.hosts]:
            for e in l:
                if e.got_business_rule:
                    e_ro = e.get_realm()
                    # Something was wrong in the conf, will be raised elsewhere
                    if not e_ro:
                        continue
                    e_r = e_ro.realm_name
                    for elt in e.business_rule.list_all_elements():
                        r_o = elt.get_realm()
                        # Something was wrong in the conf, will be raised elsewhere
                        if not r_o:
                            continue
                        elt_r = elt.get_realm().realm_name
                        if not elt_r == e_r:
                            logger.error("Business_rule '%s' got hosts from another realm: %s",
                                         e.get_full_name(), elt_r)
                            self.add_error("Error: Business_rule '%s' got hosts from another "
                                           "realm: %s" % (e.get_full_name(), elt_r))
                            r = False

        if len([realm for realm in self.realms if hasattr(realm, 'default') and realm.default]) > 1:
            err = "Error : More than one realm are set to the default realm"
            logger.error(err)
            self.add_error(err)
            r = False

        self.conf_is_correct = r


    # Explode parameters like cached_service_check_horizon in the
    # Service class in a cached_check_horizon manner, o*hp commands
    # , etc
    def explode_global_conf(self):
        clss = [Service, Host, Contact, SchedulerLink,
                PollerLink, ReactionnerLink, BrokerLink,
                ReceiverLink, ArbiterLink, HostExtInfo]
        for cls in clss:
            cls.load_global_conf(self)


    # Clean useless elements like templates because they are not needed anymore
    def remove_templates(self):
        self.hosts.remove_templates()
        self.contacts.remove_templates()
        self.services.remove_templates()
        self.servicedependencies.remove_templates()
        self.hostdependencies.remove_templates()
        self.timeperiods.remove_templates()
        self.discoveryrules.remove_templates()
        self.discoveryruns.remove_templates()



    # Add an error in the configuration error list so we can print them
    # all in one place
    def add_error(self, txt):
        err = txt
        self.configuration_errors.append(err)

        self.conf_is_correct = False


    # Now it's time to show all configuration errors
    def show_errors(self):
        for err in self.configuration_errors:
            logger.error(err)


    # Create packs of hosts and services so in a pack,
    # all dependencies are resolved
    # It create a graph. All hosts are connected to their
    # parents, and hosts without parent are connected to host 'root'.
    # services are link to the host. Dependencies are managed
    # REF: doc/pack-creation.png
    def create_packs(self, nb_packs):
        # We create a graph with host in nodes
        g = Graph()
        g.add_nodes(self.hosts)

        # links will be used for relations between hosts
        links = set()

        # Now the relations
        for h in self.hosts:
            # Add parent relations
            for p in h.parents:
                if p is not None:
                    links.add((p, h))
            # Add the others dependencies
            for (dep, tmp, tmp2, tmp3, tmp4) in h.act_depend_of:
                links.add((dep, h))
            for (dep, tmp, tmp2, tmp3, tmp4) in h.chk_depend_of:
                links.add((dep, h))

        # For services: they are link with their own host but we need
        # To have the hosts of service dep in the same pack too
        for s in self.services:
            for (dep, tmp, tmp2, tmp3, tmp4) in s.act_depend_of:
                # I don't care about dep host: they are just the host
                # of the service...
                if hasattr(dep, 'host'):
                    links.add((dep.host, s.host))
            # The other type of dep
            for (dep, tmp, tmp2, tmp3, tmp4) in s.chk_depend_of:
                links.add((dep.host, s.host))

        # For host/service that are business based, we need to
        # link them too
        for s in [s for s in self.services if s.got_business_rule]:
            for e in s.business_rule.list_all_elements():
                if hasattr(e, 'host'):  # if it's a service
                    if e.host != s.host:  # do not a host with itself
                        links.add((e.host, s.host))
                else:  # it's already a host
                    if e != s.host:
                        links.add((e, s.host))

        # Same for hosts of course
        for h in [h for h in self.hosts if h.got_business_rule]:
            for e in h.business_rule.list_all_elements():
                if hasattr(e, 'host'):  # if it's a service
                    if e.host != h:
                        links.add((e.host, h))
                else:  # e is a host
                    if e != h:
                        links.add((e, h))


        # Now we create links in the graph. With links (set)
        # We are sure to call the less add_edge
        for (dep, h) in links:
            # No host: the dependency is on a service with an unknown host. It is an error
            # already reported, the ones of the realms are looked for too
            if dep is not None and h is not None:
                g.add_edge(dep, h)
                g.add_edge(h, dep)

        # Access_list from a node il all nodes that are connected
        # with it: it's a list of ours mini_packs
        tmp_packs = g.get_accessibility_packs()

        # Now We find the default realm
        default_realm = None
        for r in self.realms:
            if hasattr(r, 'default') and r.default:
                default_realm = r

        # Now we look if all elements of all packs have the
        # same realm. If not, not good!
        for pack in tmp_packs:
            tmp_realms = set()
            for elt in pack:
                if elt.realm is not None:
                    tmp_realms.add(elt.realm)
            if len(tmp_realms) > 1:
                self.add_error("Error: the realm configuration of yours hosts is not good "
                               "because there a more than one realm in one pack (host relations):")
                for h in pack:
                    if h.realm is None:
                        err = '   the host %s do not have a realm' % h.get_name()
                        self.add_error(err)
                    else:
                        err = '   the host %s is in the realm %s' % (h.get_name(),
                                                                     h.realm.get_name())
                        self.add_error(err)
            if len(tmp_realms) == 1:  # Ok, good
                r = tmp_realms.pop()  # There is just one element
                r.packs.append(pack)
            elif len(tmp_realms) == 0:  # Hum.. no realm value? So default Realm
                if default_realm is not None:
                    default_realm.packs.append(pack)
                else:
                    err = ("Error: some hosts do not have a realm and you do not "
                           "defined a default realm!")
                    self.add_error(err)
                    for h in pack:
                        err = '    Impacted host: %s ' % h.get_name()
                        self.add_error(err)

        # The load balancing is for a loop, so all
        # hosts of a realm (in a pack) will be dispatch
        # in the schedulers of this realm
        # REF: doc/pack-agregation.png

        # Count the numbers of elements in all the realms, to compare it the total number of hosts
        nb_elements_all_realms = 0
        for r in self.realms:
            # print "Load balancing realm", r.get_name()
            nominal_schedulers = r.get_nominal_schedulers()
            nb_schedulers = len(nominal_schedulers)

            # Maybe there is no scheduler in the realm, it's can be a
            # big problem if there are elements in packs
            nb_elements = 0
            for pack in r.packs:
                nb_elements += len(pack)
                nb_elements_all_realms += len(pack)
            logger.info("Number of hosts in the realm %s: %d "
                        "(distributed in %d linked packs)",
                        r.get_name(), nb_elements, len(r.packs))

            if nb_schedulers == 0 and nb_elements != 0:
                err = "The realm %s has hosts but no scheduler!" % r.get_name()
                self.add_error(err)
                r.packs = []  # Dumb pack
                continue

            r.packs = self.spread_packs(r, nominal_schedulers)
        logger.info("Total number of hosts : %d",
                    nb_elements_all_realms)
        if len(self.hosts) != nb_elements_all_realms:
            logger.warning("There are %d hosts defined, and %d hosts dispatched in the realms. "
                           "Some hosts have been ignored", len(self.hosts), nb_elements_all_realms)
            self.add_error("There are %d hosts defined, and %d hosts dispatched in the realms. "
                           "Some hosts have been "
                           "ignored" % (len(self.hosts), nb_elements_all_realms))


    def spread_packs(self, realm, schedulers):
        """Share the packs of a realm between its schedulers.

        The biggest packs first, each one goes to the scheduler that will be the
        least loaded for its weight. The load is the number of hosts and services.
        The same configuration always gives the same result.

        :param realm: its packs are lists of hosts that must stay together
        :param schedulers: the schedulers that are not spare
        :return: the hosts of each scheduler, by the position of the scheduler
        """
        spread = {i: [] for i in range(len(schedulers))}
        # A scheduler with a weight of 0 has no host
        weights = {i: s.weight for (i, s) in enumerate(schedulers) if s.weight > 0}
        if realm.packs and not weights:
            self.add_error("The realm %s has hosts but all the schedulers have a weight of 0!"
                           % realm.get_name())
            return spread

        def get_load(pack):
            return len(pack) + sum(len(h.services) for h in pack)

        loads = dict.fromkeys(weights, 0)
        for pack in sorted(realm.packs, key=get_load, reverse=True):
            pack_load = get_load(pack)
            i = min(weights, key=lambda i: (loads[i] + pack_load) / weights[i])
            spread[i].extend(pack)
            loads[i] += pack_load
        return spread


    # Use the self.conf and make nb_parts new confs.
    # nbparts is equal to the number of schedulerlink
    # New confs are independent with checks. The only communication
    # That can be need is macro in commands
    def cut_into_parts(self):
        # print "Scheduler configured:", self.schedulers
        # I do not care about alive or not. User must have set a spare if need it
        nb_parts = len([s for s in self.schedulers if not s.spare])

        if nb_parts == 0:
            nb_parts = 1

        # We create dummy configurations for schedulers:
        # they are clone of the master
        # conf but without hosts and services (because they are dispatched between
        # theses configurations)
        self.confs = {}
        for i in range(0, nb_parts):
            # print "Create Conf:", i, '/', nb_parts -1
            cur_conf = self.confs[i] = Config()

            # Now we copy all properties of conf into the new ones
            for prop, entry in Config.properties.items():
                if entry.managed and not isinstance(entry, UnusedProp):
                    val = getattr(self, prop)
                    setattr(cur_conf, prop, val)
                    # print "Copy", prop, val

            # we need a deepcopy because each conf
            # will have new hostgroups
            cur_conf.id = i
            # The modules of the broker look for the schedulers that did not send their objects
            cur_conf.nb_instances = nb_parts
            # The retention modules look for the ones that may have the same file, spares included
            cur_conf.nb_schedulers = len(self.schedulers)
            cur_conf.scheduler_names = [s.get_name() for s in self.schedulers if not s.spare]
            cur_conf.commands = self.commands
            cur_conf.timeperiods = self.timeperiods
            # Create hostgroups with just the name and same id, but no members
            new_hostgroups = []
            for hg in self.hostgroups:
                new_hostgroups.append(hg.copy_shell())
            cur_conf.hostgroups = Hostgroups(new_hostgroups)
            cur_conf.notificationways = self.notificationways
            cur_conf.checkmodulations = self.checkmodulations
            cur_conf.macromodulations = self.macromodulations
            cur_conf.contactgroups = self.contactgroups
            cur_conf.contacts = self.contacts
            cur_conf.triggers = self.triggers
            # Create hostgroups with just the name and same id, but no members
            new_servicegroups = []
            for sg in self.servicegroups:
                new_servicegroups.append(sg.copy_shell())
            cur_conf.servicegroups = Servicegroups(new_servicegroups)
            cur_conf.hosts = []  # will be fill after
            cur_conf.services = []  # will be fill after
            # The elements of the others conf will be tag here
            cur_conf.other_elements = {}
            # if a scheduler have accepted the conf
            cur_conf.is_assigned = False
            # In the arbiter, the external commands wait here if it is not assigned
            # (see SchedulerLink.push_external_commands)
            cur_conf.external_commands = []
            cur_conf.commands_batch = None

        logger.info("Creating packs for realms")

        # Just create packs. There can be numerous ones
        # In pack we've got hosts and service
        # packs are in the realms
        # REF: doc/pack-creation.png
        self.create_packs(nb_parts)

        # We've got all big packs and get elements into configurations
        # REF: doc/pack-agregation.png
        offset = 0
        for r in self.realms:
            schedulers = r.get_nominal_schedulers()
            for i in r.packs:
                pack = r.packs[i]
                # A spare one may receive it. The retention modules look for whose hosts they are
                self.confs[i + offset].made_for = schedulers[i].get_name()
                for h in pack:
                    h.pack_id = i
                    self.confs[i + offset].hosts.append(h)
                    for s in h.services:
                        self.confs[i + offset].services.append(s)
                # Now the conf can be link in the realm
                r.confs[i + offset] = self.confs[i + offset]
            offset += len(r.packs)
            del r.packs

        # We've nearly have hosts and services. Now we want REALS hosts (Class)
        # And we want groups too
        # print "Finishing packs"
        for i in self.confs:
            # print "Finishing pack Nb:", i
            cfg = self.confs[i]

            # Create ours classes
            cfg.hosts = Hosts(cfg.hosts)
            cfg.services = Services(cfg.services)
            # Fill host groups
            for ori_hg in self.hostgroups:
                hg = cfg.hostgroups.find_by_name(ori_hg.get_name())
                mbrs = ori_hg.members
                mbrs_id = []
                for h in mbrs:
                    if h is not None:
                        mbrs_id.append(h.id)
                for h in cfg.hosts:
                    if h.id in mbrs_id:
                        hg.members.append(h)

            # And also relink the hosts with the valid hostgroups
            for h in cfg.hosts:
                orig_hgs = h.hostgroups
                nhgs = []
                for ohg in orig_hgs:
                    nhg = cfg.hostgroups.find_by_name(ohg.get_name())
                    nhgs.append(nhg)
                h.hostgroups = nhgs

            # Fill servicegroup
            for ori_sg in self.servicegroups:
                sg = cfg.servicegroups.find_by_name(ori_sg.get_name())
                mbrs = ori_sg.members
                mbrs_id = []
                for s in mbrs:
                    if s is not None:
                        mbrs_id.append(s.id)
                for s in cfg.services:
                    if s.id in mbrs_id:
                        sg.members.append(s)

            # And also relink the services with the valid servicegroups
            for h in cfg.services:
                orig_hgs = h.servicegroups
                nhgs = []
                for ohg in orig_hgs:
                    nhg = cfg.servicegroups.find_by_name(ohg.get_name())
                    nhgs.append(nhg)
                h.servicegroups = nhgs


        # Now we fill other_elements by host (service are with their host
        # so they are not tagged). The retention modules forget the hosts that are nowhere
        for i in self.confs:
            for h in self.confs[i].hosts:
                for j in [j for j in self.confs if j != i]:  # So other than i
                    self.confs[j].other_elements[h.get_name()] = i

        # We tag conf with instance_id
        for i in self.confs:
            self.confs[i].instance_id = i
            random.seed(time.time())


    def dump(self, f=None):
        """Write the objects as JSON in the text file f, or in a new temporary file"""
        dmp = {}

        for category in ("hosts",
                         "hostgroups",
                         "hostdependencies",
                         "contactgroups",
                         "contacts",
                         "notificationways",
                         "checkmodulations",
                         "macromodulations",
                         "servicegroups",
                         "services",
                         "servicedependencies",
                         "resultmodulations",
                         "businessimpactmodulations",
                         "escalations",
                         "discoveryrules",
                         "discoveryruns",
                         "schedulers",
                         "realms",
                         ):
            # The configuration received by a scheduler does not have them all
            container = getattr(self, category, [])
            objs = [jsonify_r(i) for i in container]
            if category == "services":
                objs = sorted(objs, key=lambda o: "%s/%s" %
                              (o.get("host_name", ""), o.get("service_description", "")))
            elif hasattr(container, "name_property"):
                np = container.name_property
                objs = sorted(objs, key=lambda o: o.get(np) or '')
            dmp[category] = objs

        if f is None:
            fd, path = tempfile.mkstemp(prefix='shinken-config-dump-')
            logger.info('Dumping the configuration in %s', path)
            f = os.fdopen(fd, "w", encoding="utf-8")
            close = True
        else:
            close = False
        f.write(json.dumps(dmp, indent=4, separators=(',', ': '), sort_keys=True))
        if close is True:
            f.close()


# ...
def lazy():
    # let's compute the "USER" properties and macros..
    for n in range(1, 256):
        n = str(n)
        Config.properties['$USER' + str(n) + '$'] = StringProp(default='')
        Config.macros['USER' + str(n)] = '$USER' + n + '$'

lazy()
del lazy
