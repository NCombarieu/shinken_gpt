"""French texts of the reference pages written by gen_reference.py.

The names, the types and the default values come from the code. What a name does is
written here. gen_reference.py refuses to write the pages when a text is missing, or
when a text describes something that does not exist any more; test/test_docs.py checks
that what is said to have no effect is really read by nothing.
"""

# --------------------------------------------------------------------------- objects

# Object types documented, in the order of the index page, with a title.
OBJECTS = [
    ('host', 'Hôte (host)'),
    ('service', 'Service (service)'),
    ('contact', 'Contact (contact)'),
    ('command', 'Commande (command)'),
    ('timeperiod', 'Période de temps (timeperiod)'),
    ('hostgroup', "Groupe d'hôtes (hostgroup)"),
    ('servicegroup', 'Groupe de services (servicegroup)'),
    ('contactgroup', 'Groupe de contacts (contactgroup)'),
    ('notificationway', 'Mode de notification (notificationway)'),
    ('hostdependency', "Dépendance d'hôte (hostdependency)"),
    ('servicedependency', 'Dépendance de service (servicedependency)'),
    ('escalation', 'Escalade (escalation)'),
    ('hostescalation', "Escalade d'hôte (hostescalation)"),
    ('serviceescalation', 'Escalade de service (serviceescalation)'),
    ('realm', 'Realm (realm)'),
    ('module', 'Module (module)'),
    ('arbiter', 'Daemon arbiter (arbiter)'),
    ('scheduler', 'Daemon scheduler (scheduler)'),
    ('poller', 'Daemon poller (poller)'),
    ('reactionner', 'Daemon reactionner (reactionner)'),
    ('broker', 'Daemon broker (broker)'),
    ('receiver', 'Daemon receiver (receiver)'),
    ('checkmodulation', 'Modulation de check (checkmodulation)'),
    ('macromodulation', 'Modulation de macros (macromodulation)'),
    ('resultmodulation', 'Modulation de résultat (resultmodulation)'),
    ('businessimpactmodulation', "Modulation d'impact métier (businessimpactmodulation)"),
    ('hostextinfo', "Informations étendues d'hôte (hostextinfo)"),
    ('serviceextinfo', 'Informations étendues de service (serviceextinfo)'),
    ('discoveryrule', 'Règle de découverte (discoveryrule)'),
    ('discoveryrun', 'Exécution de découverte (discoveryrun)'),
]

DAEMONS = ('arbiter', 'scheduler', 'poller', 'reactionner', 'broker', 'receiver')

# Values filled by Shinken itself: they are in the properties of the objects, but nobody
# writes them in a file.
INTERNAL = {
    'id', 'imported_from', 'unknown_members', 'is_active', 'higher_realms',
    'modified_attributes', 'config_base_dir', 'resource_macros_names',
}

# More about one type of object, before the table.
NOTES = {
    'host': "Les adresses `address0` à `address31` sont regroupées sur une ligne.",
    'service': "Un service s'attache à des hôtes par `host_name`, à des groupes d'hôtes par "
               "`hostgroup_name`, ou aux hôtes d'un modèle : voir "
               "[concepts](../02-concepts.md).",
    'contact': "Avec `notificationways`, les directives `host_notification_*` et "
               "`service_notification_*` du contact ne sont pas nécessaires.",
    'timeperiod': "Les plages s'écrivent sans nom de directive : `monday 09:00-18:00`, "
                  "`2027-03-29 00:00-24:00`, `day 1 08:00-12:00`, "
                  "`2027-01-04 / 7 08:00-12:00` (tous les 7 jours). Une ligne illisible "
                  "donne l'avertissement « invalid entry » et n'est pas appliquée.",
    'hostdependency': "`host_name` ou `hostgroup_name` désigne le maître ; "
                      "`dependent_host_name` ou `dependent_hostgroup_name`, le dépendant. "
                      "Voir [dépendances et escalades](../13-dependances-escalades.md).",
    'servicedependency': "`host_name` et `service_description` désignent le maître. "
                         "Voir [dépendances et escalades](../13-dependances-escalades.md).",
    'escalation': "Il faut le couple `first_notification`, `last_notification`, ou le couple "
                  "`first_notification_time`, `last_notification_time`. Une escalade "
                  "s'applique aux objets qui la nomment dans `escalations`.",
    'hostescalation': "Forme héritée de Nagios. Préférer un objet "
                      "[escalation](objet-escalation.md), nommé dans la directive "
                      "`escalations` de l'hôte.",
    'serviceescalation': "Forme héritée de Nagios. Préférer un objet "
                         "[escalation](objet-escalation.md), nommé dans la directive "
                         "`escalations` du service.",
    'module': "Un module a aussi ses propres paramètres : voir "
              "[paramètres des modules](parametres-modules.md). Il n'est chargé que si un "
              "daemon le nomme dans sa directive `modules`.",
    'arbiter': "L'arbiter n'a pas de fichier `daemons/*.ini` : ses autres options sont dans "
               "[shinken.cfg](directives-shinken-cfg.md).",
    'macromodulation': "Les macros à remplacer s'écrivent comme sur un hôte : `_NOM valeur`.",
    'hostextinfo': "Forme héritée de Nagios. Ces directives s'écrivent aussi sur l'hôte, dont "
                   "la valeur est prioritaire.",
    'serviceextinfo': "Forme héritée de Nagios. Ces directives s'écrivent aussi sur le "
                      "service, dont la valeur est prioritaire.",
    'discoveryrule': "Lu seulement par `shinken-discovery` : voir "
                     "[découverte](../23-decouverte.md). Toute autre directive est une "
                     "condition sur une donnée découverte (`openports ^80$`) ; `!clé` inverse "
                     "la condition. `+clé` et `-clé` ajoutent ou retirent une valeur dans "
                     "l'objet créé.",
    'discoveryrun': "Lu seulement par `shinken-discovery` : voir "
                    "[découverte](../23-decouverte.md). Toute autre directive est une "
                    "condition : le script n'est lancé que sur les hôtes dont les données "
                    "découvertes y répondent.",
}
for _daemon in ('scheduler', 'poller', 'reactionner', 'broker', 'receiver'):
    NOTES[_daemon] = (
        "Cette déclaration est lue par l'arbiter, sauf mention contraire. Les options du "
        "processus lui-même sont dans `daemons/%sd.ini` : voir "
        "[options des daemons](options-daemons-ini.md)." % _daemon)

# What an absent directive becomes, when the property has no default value but the
# configuration is accepted without it.
ABSENT = {
    'host': {
        'address': 'valeur de `host_name`',
        'alias': 'valeur de `host_name`',
        'check_period': 'toujours',
        'notification_period': 'toujours',
        'realm': 'realm par défaut',
        'initial_state': '`UP`, en attente',
    },
    'service': {
        'host_name': "**obligatoire**, ou `hostgroup_name`, ou hôtes d'un modèle",
        'check_period': 'toujours',
        'notification_period': 'toujours',
        'initial_state': '`OK`, en attente',
    },
    'contact': {name: '**obligatoire**, sauf avec `notificationways`' for name in (
        'host_notification_commands', 'host_notification_period',
        'service_notification_commands', 'service_notification_period')},
    'notificationway': {},
    'command': {'module_type': '`fork`'},
    'hostgroup': {'alias': '', 'hostgroup_members': ''},
    'servicegroup': {'alias': '', 'servicegroup_members': ''},
    'contactgroup': {'alias': '', 'contactgroup_members': ''},
    'hostdependency': {
        'host_name': '**obligatoire**, ou `hostgroup_name`',
        'dependent_host_name': '**obligatoire**, ou `dependent_hostgroup_name`',
    },
    'servicedependency': {
        'host_name': '**obligatoire**, ou `hostgroup_name`',
        'dependent_host_name': 'hôtes du maître, sauf avec `dependent_hostgroup_name`',
    },
    'escalation': {name: '**obligatoire**, par couple' for name in (
        'first_notification', 'last_notification', 'first_notification_time',
        'last_notification_time')},
    'checkmodulation': {'check_period': 'toujours'},
    'macromodulation': {'modulation_period': 'toujours'},
    'resultmodulation': {'modulation_period': 'toujours'},
    'businessimpactmodulation': {'modulation_period': 'toujours'},
    'arbiter': {'host_name': 'nom de la machine'},
    'hostextinfo': {'host_name': 'bloc ignoré, avec un avertissement'},
    'serviceextinfo': {'host_name': 'bloc ignoré, avec un avertissement'},
}
for _type in ('contact', 'notificationway'):
    for _name in ('host_notification_options', 'service_notification_options'):
        ABSENT[_type][_name] = 'aucun événement'
for _type in ('hostescalation', 'serviceescalation'):
    ABSENT[_type] = dict(
        ABSENT['escalation'],
        host_name='**obligatoire**, ou `hostgroup_name`',
        hostgroup_name='**obligatoire**, ou `host_name`',
        contacts='**obligatoire**, ou `contact_groups`',
        contact_groups='**obligatoire**, ou `contacts`')
for _daemon in ('scheduler', 'poller', 'reactionner', 'broker', 'receiver'):
    ABSENT[_daemon] = {'use_timezone': '`use_timezone` de shinken.cfg',
                       'realm': 'realm par défaut'}

# Directives that nothing reads, for each type of object. The code accepts them, and may send
# them to the modules of the broker, but none of the modules of this version uses them.
UNREAD = {
    'host': {
        'retain_status_information', 'retain_nonstatus_information',
        'failure_prediction_enabled', 'trending_policies', 'custom_views', 'icon_set',
        'vrml_image', '2d_coords',
    },
    'service': {
        'retain_status_information', 'retain_nonstatus_information',
        'failure_prediction_enabled', 'trending_policies', 'custom_views', 'icon_set',
        'merge_host_contacts', 'parallelize_check', 'aggregation',
    },
    'contact': {'expert', 'retain_status_information'},
    'hostextinfo': {'vrml_image', '2d_coords'},
    'arbiter': {'realm', 'manage_sub_realms', 'manage_arbiters', 'polling_interval', 'passive',
                'use_timezone'},
    'scheduler': {'manage_sub_realms', 'manage_arbiters', 'polling_interval', 'passive'},
    'poller': {'manage_arbiters', 'min_workers'},
    'reactionner': {'manage_arbiters', 'min_workers'},
    'broker': {'polling_interval', 'passive'},
    'receiver': {'manage_arbiters', 'polling_interval', 'passive'},
}

# Why, or what to use instead. The key is "name" or "name:type".
UNREAD_NOTES = {
    'retain_status_information': "La rétention garde toujours l'état : voir "
                                 "[rétention](../25-retention.md).",
    'retain_nonstatus_information': "La rétention garde toujours les commentaires et les "
                                    "réglages : voir [rétention](../25-retention.md).",
    'retain_status_information:contact': "La rétention garde toujours les réglages du contact.",
    'failure_prediction_enabled': "Affiché par Livestatus, toujours à 0.",
    'merge_host_contacts': "Un service sans `contacts` ni `contact_groups` prend ceux de son "
                           "hôte.",
    'parallelize_check': "Les checks sont toujours lancés en parallèle.",
    'min_workers': "Le daemon lance toujours `max_workers` processus.",
    'realm:arbiter': "L'arbiter gère tous les realms.",
    'use_timezone:arbiter': "Utiliser `use_timezone` de shinken.cfg.",
    'passive:scheduler': "`passive` se règle sur les pollers et les reactionners.",
    'manage_arbiters': "Seul un broker en tient compte.",
}

# The key is the name of the directive, valid for every type of object that has it, or
# "name:type", which wins.
DESCRIPTIONS = {
    # common
    'use': "Modèles dont l'objet hérite, séparés par des virgules. Le premier est prioritaire.",
    'name': "Nom du modèle, utilisé par `use` dans les autres objets.",
    'register': "0 = l'objet n'est qu'un modèle, il n'est pas créé.",
    'definition_order': "Quand deux objets portent le même nom, celui qui a la valeur la plus "
                        "basse est gardé. À égalité, voir `conflict_policy` dans "
                        "[shinken.cfg](directives-shinken-cfg.md).",
    'alias': "Nom long, affiché dans les interfaces.",
    'notes': "Texte libre, affiché dans les interfaces.",
    'notes_url': "Adresse d'une documentation, affichée dans les interfaces.",
    'action_url': "Adresse d'une page d'action, affichée dans les interfaces.",
    'icon_image': "Image de l'objet, transmise par Livestatus aux interfaces.",
    'icon_image_alt': "Texte de remplacement de `icon_image`.",

    # host and service
    'host_name': "Nom unique de l'hôte.",
    'host_name:service': "Hôtes auxquels le service est attaché, séparés par des virgules.",
    'host_name:hostdependency': "Hôtes maîtres.",
    'host_name:servicedependency': "Hôtes du service maître.",
    'host_name:hostescalation': "Hôtes concernés.",
    'host_name:serviceescalation': "Hôtes du service concerné.",
    'host_name:hostextinfo': "Hôte complété, un seul : une liste est ignorée, sans "
                             "avertissement.",
    'host_name:serviceextinfo': "Hôte du service complété.",
    'host_name:arbiter': "Nom de la machine de l'arbiter, comparé à celui du système. Il sert à "
                         "un arbiter pour savoir laquelle des déclarations est la sienne, sauf "
                         "s'il est lancé avec `-n <arbiter_name>`.",
    'address': "Adresse à laquelle les autres daemons joignent celui-ci. Voir aussi "
               "`satellitemap`.",
    'address:host': "Adresse IP ou nom DNS donné aux checks (`$HOSTADDRESS$`).",
    'address0 … address31': "Adresses supplémentaires, pour les checks (`$HOSTADDRESS0$` à "
                            "`$HOSTADDRESS31$`).",
    'display_name': "Nom affiché dans les interfaces à la place du nom de l'objet.",
    'parents': "Hôtes parents dans le réseau. Un hôte en panne est UNREACHABLE, au lieu de "
               "DOWN, quand tous ses parents sont en panne.",
    'hostgroups': "Groupes auxquels l'hôte appartient.",
    'hostgroup_name': "Nom unique du groupe.",
    'hostgroup_name:service': "Groupes d'hôtes dont chaque hôte reçoit le service.",
    'hostgroup_name:hostdependency': "Groupes d'hôtes maîtres.",
    'hostgroup_name:servicedependency': "Groupes d'hôtes du service maître.",
    'hostgroup_name:hostescalation': "Groupes d'hôtes concernés.",
    'hostgroup_name:serviceescalation': "Groupes d'hôtes du service concerné.",
    'service_description': "Nom du service, unique pour un hôte. Les caractères de "
                           "`illegal_object_name_chars` sont refusés.",
    'service_description:servicedependency': "Service maître.",
    'service_description:serviceescalation': "Service concerné.",
    'service_description:serviceextinfo': "Service complété.",
    'servicegroups': "Groupes auxquels le service appartient.",
    'check_command': "Commande de check, puis ses arguments séparés par `!` "
                     "(`check_tcp!443`).",
    'check_command:host': "Commande de check, puis ses arguments séparés par `!`. Avec "
                          "`_internal_host_up`, l'hôte est toujours UP et rien n'est lancé.",
    'check_command:checkmodulation': "Commande qui remplace le `check_command` de l'objet.",
    'check_interval': "Minutes entre deux checks quand l'état est OK, UP, ou en panne "
                      "confirmée (HARD). 0 = pas de check périodique.",
    'check_interval:host': "Minutes entre deux checks quand l'état est UP, ou en panne "
                           "confirmée (HARD). 0 = toutes les 5 minutes.",
    'retry_interval': "Minutes entre deux checks pendant un problème pas encore confirmé "
                      "(SOFT). 0 = comme `check_interval`.",
    'max_check_attempts': "Nombre de résultats en échec, à la suite, avant que le problème soit "
                          "confirmé (HARD). Même avec 1, un objet qui n'a encore jamais eu de "
                          "résultat passe d'abord par SOFT.",
    'check_period': "Période pendant laquelle Shinken lance les checks actifs.",
    'check_period:checkmodulation': "Période pendant laquelle la modulation s'applique.",
    'active_checks_enabled': "1 = Shinken lance lui-même les checks.",
    'passive_checks_enabled': "1 = accepter les résultats envoyés de l'extérieur.",
    'check_freshness': "1 = lancer `check_command` quand les résultats passifs n'arrivent plus. "
                       "Ne vaut que si les checks passifs sont acceptés et les checks actifs "
                       "désactivés.",
    'freshness_threshold': "Âge maximal du dernier résultat, en **secondes**. "
                           "`additional_freshness_latency` s'y ajoute. 0 = pas de contrôle.",
    'obsess_over_host': "1 = lancer `ochp_command` après chaque check de l'hôte. Il faut aussi "
                        "`obsess_over_hosts=1` dans shinken.cfg.",
    'obsess_over_service': "1 = lancer `ocsp_command` après chaque check du service. Il faut "
                           "aussi `obsess_over_services=1` dans shinken.cfg.",
    'event_handler': "Commande lancée à chaque échec non confirmé (SOFT), à la confirmation de "
                     "la panne et au retour à la normale. Voir "
                     "[event handlers](../14-flapping-et-event-handlers.md).",
    'event_handler_enabled': "1 = lancer `event_handler`.",
    'flap_detection_enabled': "1 = détecter les changements d'état trop fréquents.",
    'flap_detection_options': "États comptés comme un changement : `o`, `d`, `u` pour un hôte ; "
                              "`o`, `w`, `c`, `u` pour un service.",
    'low_flap_threshold': "Pourcentage de changements d'état sous lequel le flapping cesse. "
                          "-1 = seuil global de shinken.cfg.",
    'high_flap_threshold': "Pourcentage de changements d'état au-dessus duquel le flapping "
                           "commence. -1 = seuil global de shinken.cfg.",
    'process_perf_data': "0 = les données de performance ne sont ni gardées, ni transmises aux "
                         "modules.",
    'contacts': "Contacts prévenus. Livestatus ne montre l'objet qu'à eux quand l'interface "
                "envoie un nom d'utilisateur.",
    'contacts:escalation': "Contacts prévenus pendant l'escalade.",
    'contacts:hostescalation': "Contacts prévenus pendant l'escalade.",
    'contacts:serviceescalation': "Contacts prévenus pendant l'escalade.",
    'contact_groups': "Groupes de contacts, ajoutés à `contacts`.",
    'notification_interval': "Minutes entre deux rappels. 0 = pas de rappel.",
    'notification_interval:escalation': "Minutes entre deux rappels pendant l'escalade. "
                                        "-1 = valeur de l'objet.",
    'notification_interval:hostescalation': "Minutes entre deux rappels pendant l'escalade.",
    'notification_interval:serviceescalation': "Minutes entre deux rappels pendant "
                                               "l'escalade.",
    'first_notification_delay': "Minutes d'attente avant la première notification, comptées "
                                "depuis l'état HARD.",
    'notification_period': "Période pendant laquelle les notifications partent.",
    'notification_options': "Événements notifiés. Hôte : `d` (DOWN), `u` (UNREACHABLE), `r` "
                            "(retour), `f` (flapping), `s` (downtime), `n` (aucun). Service : "
                            "`w`, `u`, `c`, `r`, `f`, `s`, `n`.",
    'notifications_enabled': "1 = envoyer les notifications.",
    'stalking_options': "États pour lesquels tout changement de la sortie du check est écrit "
                        "dans `schedulerd.log` : `o`, `w`, `c`, `u`.",
    'stalking_options:host': "À ne pas utiliser : dans cette version, le journal reçoit les "
                             "sorties qui n'ont **pas** changé. Sur un service, la directive "
                             "marche : voir [changements de texte]"
                             "(../14-flapping-et-event-handlers.md"
                             "#changements-de-texte-stalking_options).",
    'is_volatile': "1 = chaque résultat en échec confirmé déclenche une notification et un "
                   "event handler.",
    'initial_state': "État supposé avant le premier check : `o`, `d`, `u` pour un hôte ; `o`, "
                     "`w`, `c`, `u` pour un service.",
    'initial_output': "Sortie affichée avant le premier check.",
    'business_impact': "Importance métier, de 0 (faible) à 5 (critique). Voir "
                       "`min_business_impact` des contacts.",
    'business_impact:businessimpactmodulation': "Importance métier donnée à l'objet pendant la "
                                                "période.",
    'maintenance_period': "Période de maintenance régulière : Shinken pose un downtime pendant "
                          "chaque plage.",
    'maintenance_check_command': "Commande qui dit si l'objet est en maintenance. Code retour "
                                 "0 = en production, 2 = en maintenance : un downtime est posé. "
                                 "Un autre code est signalé dans le journal.",
    'maintenance_check_interval': "Minutes entre deux `maintenance_check_command`. 0 = 5 minutes. "
                                  "Le downtime posé dure 3 fois cet intervalle, sauf s'il est "
                                  "renouvelé.",
    'maintenance_retry_interval': "Minutes entre deux `maintenance_check_command` quand le "
                                  "dernier a dit « en maintenance ». 0 = comme "
                                  "`maintenance_check_interval`.",
    'maintenance_check_period': "Période pendant laquelle `maintenance_check_command` est "
                                "lancée. Vide = toujours.",
    'maintenance_checks_enabled': "1 = lancer `maintenance_check_command`. Il faut aussi que les "
                                  "checks actifs de l'objet soient activés.",
    'poller_tag': "Tag des pollers qui exécutent les checks. Il passe avant celui de la "
                  "commande.",
    'poller_tag:command': "Tag des pollers qui exécutent la commande, sauf si l'hôte ou le "
                          "service a le sien.",
    'reactionner_tag': "Tag des reactionners qui exécutent les event handlers et les "
                       "notifications. Il passe avant celui de la commande.",
    'reactionner_tag:command': "Tag des reactionners qui exécutent la commande, sauf si l'hôte "
                               "ou le service a le sien.",
    'priority': "Ordre dans lequel les checks en attente sont donnés aux pollers : la valeur la "
                "plus basse d'abord.",
    'escalations': "Objets [escalation](objet-escalation.md) appliqués.",
    'service_dependencies': "Services maîtres de celui-ci, sous la forme "
                            "`hôte,service,hôte,service`.",
    'host_dependency_enabled': "0 = le service ne dépend plus de son hôte : ses notifications "
                               "partent même si l'hôte est en panne.",
    'duplicate_foreach': "Nom d'une macro d'hôte (`_DISKS`). Le service est créé une fois pour "
                         "chaque valeur de cette macro. Voir "
                         "[un service par valeur](../22-duplicate-foreach.md).",
    'default_value': "Valeur des clés de `duplicate_foreach` qui n'en ont pas.",
    'trigger': "Code Python lancé par le scheduler après chaque résultat, avec les droits du "
               "daemon. `\\n` y marque une fin de ligne. Voir [triggers]"
               "(../21-business-rules.md#calculer-un-état-en-python-triggers).",
    'trigger_name': "Nom d'un fichier `<nom>.trig` d'un dossier `triggers_dir`, lancé par le "
                    "scheduler après chaque résultat, avec les droits du daemon. Voir [triggers]"
                    "(../21-business-rules.md#calculer-un-état-en-python-triggers).",
    'trigger_broker_raise_enabled': "1 = le résultat n'est publié qu'après le passage du "
                                    "trigger.",
    'checkmodulations': "Objets [checkmodulation](objet-checkmodulation.md) : autre commande de "
                        "check selon la période.",
    'macromodulations': "Objets [macromodulation](objet-macromodulation.md) : autres macros "
                        "selon la période.",
    'resultmodulations': "Objets [resultmodulation](objet-resultmodulation.md) : autre code "
                         "retour selon la période.",
    'business_impact_modulations': "Objets "
                                   "[businessimpactmodulation](objet-businessimpactmodulation.md)"
                                   " : autre importance métier selon la période.",
    'labels': "Étiquettes utilisables dans une règle métier (`l:étiquette`).",
    'service_overrides': "Change une directive d'un service de l'hôte : "
                         "`service,directive valeur`.",
    'service_excludes': "Services à ne pas créer sur cet hôte : noms, `r:expression régulière`, "
                        "ou `*` pour tous.",
    'service_includes': "Seuls ces services sont créés sur l'hôte. Passe avant "
                        "`service_excludes`.",
    'business_rule_output_template': "Modèle de la sortie d'une règle métier. Voir "
                                     "[règles métier](../21-business-rules.md).",
    'business_rule_smart_notifications': "1 = pas de notification de la règle métier quand tous "
                                         "ses problèmes sont acquittés.",
    'business_rule_downtime_as_ack': "1 = un élément en downtime compte comme acquitté pour "
                                     "`business_rule_smart_notifications`.",
    'business_rule_host_notification_options': "Remplace `notification_options` des hôtes "
                                               "membres de la règle métier.",
    'business_rule_service_notification_options': "Remplace `notification_options` des services "
                                                  "membres de la règle métier.",
    'time_to_orphanage': "Secondes après lesquelles un check envoyé, dont le résultat n'est pas "
                         "revenu, est abandonné et relancé. 0 = jamais. Vaut aussi pour les "
                         "event handlers et les notifications ; avec 0, une notification est "
                         "quand même renvoyée après 300 secondes.",
    'snapshot_command': "Commande lancée pendant un problème, pour garder une trace (liste des "
                        "processus, par exemple). Son résultat va aux modules du broker ; aucun "
                        "module livré ne le garde. Voir [snapshots]"
                        "(../14-flapping-et-event-handlers.md#snapshots).",
    'snapshot_enabled': "1 = lancer `snapshot_command`.",
    'snapshot_period': "Période pendant laquelle `snapshot_command` peut être lancée.",
    'snapshot_criteria': "États pendant lesquels `snapshot_command` est lancée.",
    'snapshot_interval': "Minutes, au minimum, entre deux `snapshot_command`.",
    'statusmap_image': "Image de l'hôte sur une carte, transmise par Livestatus aux "
                       "interfaces.",
    '3d_coords': "Position `x,y,z` de l'hôte, transmise par Livestatus (`x_3d`, `y_3d`, "
                 "`z_3d`).",
    'realm': "Realm qui supervise l'hôte. Voir "
             "[architecture distribuée](../20-architecture-distribuee.md).",
    'realm:hostgroup': "Realm donné aux hôtes du groupe qui n'en ont pas.",

    # contact and notificationway
    'contact_name': "Nom unique du contact. Le même que son compte dans Thruk.",
    'alias:contact': "Nom long du contact. Thruk l'écrit comme auteur de ses commandes. Sans "
                     "lui (`none`), c'est `contact_name`.",
    'contactgroups': "Groupes auxquels le contact appartient.",
    'email': "Adresse électronique (`$CONTACTEMAIL$`).",
    'pager': "Numéro de téléphone (`$CONTACTPAGER$`).",
    'password': "Mot de passe pour une interface qui lit les contacts de Shinken. Aucun module "
                "livré ne le lit : ne pas y mettre un vrai mot de passe.",
    'is_admin': "Droits d'administration dans une interface externe. Sans effet avec les "
                "modules livrés.",
    'can_submit_commands': "Transmis par Livestatus : une interface comme Thruk peut s'en servir "
                           "pour autoriser les commandes. Shinken ne le vérifie pas.",
    'notificationways': "Objets [notificationway](objet-notificationway.md) du contact.",
    'notificationway_name': "Nom unique du mode de notification.",
    'host_notifications_enabled': "0 = aucune notification d'hôte.",
    'service_notifications_enabled': "0 = aucune notification de service.",
    'host_notification_period': "Période des notifications d'hôte.",
    'service_notification_period': "Période des notifications de service.",
    'host_notification_options': "Événements d'hôte notifiés : `d` (DOWN), `u` (UNREACHABLE), "
                                 "`r` (retour), `f` (flapping), `s` (downtime), `n` (aucun).",
    'service_notification_options': "Événements de service notifiés : `w` (WARNING), `u` "
                                    "(UNKNOWN), `c` (CRITICAL), `r` (retour), `f` (flapping), "
                                    "`s` (downtime), `n` (aucun).",
    'host_notification_commands': "Commandes lancées pour une notification d'hôte.",
    'service_notification_commands': "Commandes lancées pour une notification de service.",
    'min_business_impact': "Importance métier minimale des objets notifiés.",

    # command
    'command_name': "Nom unique de la commande.",
    'command_line': "Ligne lancée par le poller ou le reactionner, une fois ses "
                    "[macros](macros.md) remplacées.",
    'module_type': "Type du module qui exécute la commande. `fork` = un processus. Une "
                   "`command_line` qui commence par `_xxx` prend le module `xxx`.",
    'timeout': "Durée maximale en secondes. -1 = limite de shinken.cfg.",
    'enable_environment_macros': "1 = donner aussi les macros à cette commande dans ses "
                                 "variables d'environnement (`NAGIOS_*`).",
    'priority:command': "Ordre dans lequel les checks en attente sont donnés aux pollers : la "
                        "valeur la plus basse d'abord. Celle de l'hôte ou du service passe "
                        "avant.",

    # timeperiod
    'timeperiod_name': "Nom unique de la période.",
    'alias:timeperiod': "Nom long de la période.",
    'exclude': "Périodes retirées de celle-ci (jours fériés, par exemple).",
    'dateranges': "Plages de dates et d'heures : voir plus haut.",

    # groups
    'servicegroup_name': "Nom unique du groupe.",
    'contactgroup_name': "Nom unique du groupe.",
    'members': "Hôtes du groupe. `*` = tous.",
    'members:servicegroup': "Services du groupe : `hôte,service,hôte,service`.",
    'members:contactgroup': "Contacts du groupe.",
    'members:realm': "Valeur de la macro `$REALMMEMBERS$`. N'attache aucun hôte : utiliser la "
                     "directive `realm` de l'hôte ou du groupe d'hôtes.",
    'hostgroup_members': "Autres groupes dont les hôtes sont ajoutés à celui-ci.",
    'servicegroup_members': "Autres groupes dont les services sont ajoutés à celui-ci.",
    'contactgroup_members': "Autres groupes dont les contacts sont ajoutés à celui-ci.",

    # dependencies
    'dependent_host_name': "Hôtes dépendants.",
    'dependent_hostgroup_name': "Groupes d'hôtes dépendants.",
    'dependent_service_description': "Service dépendant.",
    'execution_failure_criteria': "États du maître qui suspendent les checks du dépendant : "
                                  "`o`, `w`, `u`, `c`, `p` (en attente), `n` (aucun).",
    'execution_failure_criteria:hostdependency': "États du maître qui suspendent les checks du "
                                                 "dépendant : `o`, `d`, `u`, `p` (en attente), "
                                                 "`n` (aucun).",
    'notification_failure_criteria': "États du maître qui suspendent les notifications du "
                                     "dépendant. Mêmes lettres que "
                                     "`execution_failure_criteria`.",
    'dependency_period': "Période pendant laquelle la dépendance s'applique.",
    'inherits_parent': "1 = le dépendant suit aussi les dépendances du maître, pour ses "
                       "checks seulement.",
    'explode_hostgroup': "1 = avec `hostgroup_name`, créer la dépendance dans chaque hôte du "
                         "groupe, entre deux de ses services.",

    # escalations
    'escalation_name': "Nom unique de l'escalade.",
    'first_notification': "Numéro de la première notification concernée.",
    'last_notification': "Numéro de la dernière notification concernée. 0 = sans fin.",
    'first_notification_time': "Minutes de problème à partir desquelles l'escalade "
                               "s'applique.",
    'last_notification_time': "Minutes de problème après lesquelles l'escalade cesse. "
                              "0 = sans fin.",
    'escalation_period': "Période pendant laquelle l'escalade s'applique.",
    'escalation_options': "États concernés : `d`, `u`, `r` pour un hôte ; `w`, `u`, `c`, `r` "
                          "pour un service.",

    # realm
    'realm_name': "Nom unique du realm.",
    'realm_members': "Realms contenus dans celui-ci.",
    'default': "1 = realm des hôtes et des daemons qui n'en nomment pas. Un seul realm doit "
               "l'avoir.",
    'broker_complete_links': "0 = chaque morceau de la configuration est confié à un seul broker "
                             "du realm. 1 = tous les brokers du realm reçoivent tout.",

    # module
    'module_name': "Nom unique du module, à écrire dans la directive `modules` d'un daemon.",
    'module_type:module': "Type du module. Il doit être celui que le module annonce, pas le nom "
                          "de son dossier. `_` et `-` se valent.",
    'modules:module': "Modules chargés par ce module (`logstore-sqlite` pour Livestatus).",

    # daemons
    'port': "Port TCP du daemon, le même que dans son fichier `.ini`.",
    'port:arbiter': "Port TCP sur lequel l'arbiter écoute.",
    'realm:daemon': "Realm du daemon.",
    'spare': "1 = daemon de secours, utilisé quand un autre tombe. Voir "
             "[architecture distribuée](../20-architecture-distribuee.md).",
    'manage_sub_realms': "1 = travailler aussi pour les realms contenus dans le sien.",
    'manage_arbiters': "1 = recevoir aussi les événements de l'arbiter, dont ses lignes de "
                       "journal.",
    'modules': "Modules chargés par le daemon : valeurs de `module_name`.",
    'poller_tags': "Tags servis par ce poller. `None` = les checks sans tag.",
    'reactionner_tags': "Tags servis par ce reactionner. `None` = les actions sans tag.",
    'passive': "1 = le daemon n'ouvre aucune connexion : ce sont les schedulers qui lui "
               "apportent le travail et reprennent les résultats.",
    'max_workers': "Nombre de processus qui exécutent les commandes, pour chaque module "
                   "d'exécution. 0 = un par processeur.",
    'processes_by_worker': "Nombre de commandes qu'un processus mène en même temps.",
    'polling_interval': "Secondes entre deux demandes de travail aux schedulers. Un daemon "
                        "inoccupé attend jusqu'à 5 fois plus.",
    'max_q_size': "Nombre maximal d'actions en attente dans le daemon. 0 = calculé avec "
                  "`q_factor`.",
    'q_factor': "Sans `max_q_size`, la limite est `q_factor` × nombre de processus × "
                "`processes_by_worker`. 0 = pas de limite.",
    'results_batch': "Nombre maximal de résultats envoyés en une requête. 0 = tous.",
    'broks_batch': "Nombre maximal d'événements demandés en une requête. 0 = tous.",
    'harakiri_threshold': "Mémoire au-delà de laquelle le daemon se remplace par un nouveau "
                          "processus : `<n>`, `<n>K`, `<n>M` ou `<n>G`. Il faut "
                          "`graceful_enabled=1` dans son fichier `.ini`.",
    'use_ssl': "1 = joindre ce daemon en HTTPS. Sans valeur ici, celle de shinken.cfg. Voir "
               "[sécurité](../../exploitation/09-securite.md).",
    'hard_ssl_name_check': "1 = refuser un certificat dont le nom n'est pas celui de `address`.",
    'weight': "Part des hôtes du realm confiée à ce scheduler, comparée au poids des autres. "
              "0 = aucun hôte ; un realm ne peut pas n'avoir que des poids 0.",
    'skip_initial_broks': "1 = ne pas envoyer l'état de tous les objets à un broker qui se "
                          "connecte. Les interfaces restent alors incomplètes jusqu'aux checks "
                          "suivants.",
    'satellitemap': "Autre adresse à donner à ce daemon pour joindre un autre daemon : "
                    "`nom=adresse:port`, séparés par des virgules. Utile derrière un NAT.",
    'check_interval:daemon': "Secondes entre deux tests de vie du daemon par l'arbiter.",
    'max_check_attempts:daemon': "Nombre de tests de vie manqués, à la suite, avant que le daemon "
                                 "soit déclaré mort.",
    'timeout:daemon': "Secondes d'attente d'un test de vie.",
    'data_timeout': "Secondes d'attente d'un envoi de configuration ou de données.",
    'use_timezone': "Fuseau horaire du daemon (`Europe/Paris`).",
    'direct_routing': "1 = envoyer les commandes directement au scheduler de l'hôte, sans passer "
                      "par l'arbiter.",
    'accept_passive_unknown_check_results': "1 = signaler aux modules du broker le résultat "
                                            "passif d'un hôte ou d'un service inconnu. Rien "
                                            "n'est créé. 0 = un avertissement dans le journal.",

    # modulations
    'modulation_period': "Période pendant laquelle la modulation s'applique.",
    'exit_codes_match': "Codes retour remplacés, séparés par des virgules.",
    'exit_code_modulation': "Code retour donné à la place.",

    # discovery
    'creation_type': "Objet créé par la règle : `host` ou `service`.",
    'discoveryrule_order': "Ordre d'application des règles, croissant.",
    'discoveryrun_command': "Commande lancée, avec le nom d'une commande déclarée.",
}
for _type in ('checkmodulation', 'macromodulation', 'resultmodulation', 'discoveryrule',
              'discoveryrun'):
    DESCRIPTIONS[_type + '_name'] = "Nom unique de l'objet."
DESCRIPTIONS['business_impact_modulation_name'] = "Nom unique de l'objet."
for _number in range(1, 7):
    DESCRIPTIONS['address%d:contact' % _number] = (
        "Autre moyen de joindre le contact (`$CONTACTADDRESS%d$`)." % _number)
for _daemon in DAEMONS:
    DESCRIPTIONS[_daemon + '_name'] = "Nom unique du daemon."
    for _name in ('check_interval', 'max_check_attempts', 'timeout', 'realm'):
        DESCRIPTIONS['%s:%s' % (_name, _daemon)] = DESCRIPTIONS[_name + ':daemon']
del DESCRIPTIONS['check_interval:daemon'], DESCRIPTIONS['max_check_attempts:daemon']
del DESCRIPTIONS['timeout:daemon'], DESCRIPTIONS['realm:daemon']

# ----------------------------------------------------------------------- shinken.cfg

# Directives read as text, before the others: they are not in Config.properties.
FILE_DIRECTIVES = [
    ('cfg_dir', 'chemin', "Dossier dont tous les fichiers `.cfg` sont chargés, sous-dossiers "
                          "compris, dans l'ordre alphabétique. Répétable : les dossiers sont lus "
                          "dans l'ordre des lignes. Un sous-dossier illisible est ignoré, avec "
                          "un avertissement."),
    ('cfg_file', 'chemin', "Fichier chargé. Répétable."),
    ('resource_file', 'chemin', "Comme `cfg_file`. Les macros `$NOM$` peuvent aussi être dans un "
                                "dossier chargé par `cfg_dir`, comme `resource.d`."),
    ('triggers_dir', 'chemin', "Dossier de fichiers `.trig`, sous-dossiers compris : voir "
                               "`trigger_name` d'un [hôte](objet-host.md). Répétable. L'arbiter "
                               "écrit l'avertissement « Guessing the property triggers_dir "
                               "type », sans conséquence."),
]

CONFIG_DESCRIPTIONS = {
    # scheduling
    'interval_length': "Durée, en secondes, d'une « minute » dans `check_interval`, "
                       "`retry_interval`, `notification_interval`, etc.",
    'max_service_check_spread': "Minutes sur lesquelles sont étalés les premiers checks des "
                                "nouveaux services, et les checks en retard après un arrêt.",
    'max_host_check_spread': "Minutes sur lesquelles sont étalés les premiers checks des "
                             "nouveaux hôtes, et les checks en retard après un arrêt.",
    'service_check_timeout': "Durée maximale, en secondes, d'un check de service.",
    'host_check_timeout': "Durée maximale, en secondes, d'un check d'hôte.",
    'timeout_exit_status': "Code retour d'un check arrêté parce qu'il est trop long. "
                           "2 = CRITICAL.",
    'event_handler_timeout': "Durée maximale, en secondes, d'un event handler.",
    'notification_timeout': "Durée maximale, en secondes, d'une commande de notification.",
    'perfdata_timeout': "Durée maximale, en secondes, de `host_perfdata_command` et de "
                        "`service_perfdata_command`.",
    'ochp_timeout': "Durée maximale, en secondes, de `ochp_command`.",
    'ocsp_timeout': "Durée maximale, en secondes, de `ocsp_command`.",
    'max_plugins_output_length': "Taille maximale, en caractères, de la sortie gardée d'un plugin.",
    'execute_service_checks': "0 = aucun check actif de service.",
    'execute_host_checks': "0 = aucun check actif d'hôte.",
    'accept_passive_service_checks': "0 = refuser tous les résultats passifs de services.",
    'accept_passive_host_checks': "0 = refuser tous les résultats passifs d'hôtes.",
    'use_aggressive_host_checking': "0 = le code retour 1 d'un check d'hôte veut dire UP. "
                                    "1 = il veut dire DOWN.",
    'cached_host_check_horizon': "Âge maximal, en secondes, du résultat d'un hôte maître pour "
                                 "qu'une dépendance s'en serve sans relancer son check.",
    'cached_service_check_horizon': "Âge maximal, en secondes, du résultat d'un service maître "
                                    "pour qu'une dépendance s'en serve sans relancer son check.",
    'check_for_orphaned_services': "0 = ne pas relancer les checks de services dont le résultat "
                                   "ne revient pas : voir `time_to_orphanage`.",
    'check_for_orphaned_hosts': "0 = ne pas relancer les checks d'hôtes dont le résultat ne "
                                "revient pas : voir `time_to_orphanage`.",
    'check_service_freshness': "0 = pas de contrôle de fraîcheur des services.",
    'check_host_freshness': "0 = pas de contrôle de fraîcheur des hôtes.",
    'additional_freshness_latency': "Secondes ajoutées à `freshness_threshold`.",
    'retention_update_interval': "Minutes entre deux sauvegardes de l'état par le module de "
                                 "rétention. 0 = seulement à l'arrêt.",
    'use_retained_program_state': "1 = la rétention garde les réglages globaux changés par une "
                                  "commande externe (`DISABLE_NOTIFICATIONS`…). 0 = la "
                                  "configuration revient à chaque redémarrage ou rechargement.",
    'cleaning_queues_interval': "Secondes entre deux nettoyages des files du scheduler, quand "
                                "un satellite ne vient plus les vider. 0 = jamais.",

    # states
    'enable_problem_impacts_states_change': "1 = ce qui dépend d'un élément en panne passe en "
                                            "UNREACHABLE (hôte) ou UNKNOWN (service).",
    'enable_problem_impacts_states_reprocessing': "1 = recalculer les problèmes et leurs impacts "
                                                  "au chargement de la rétention. Ne vaut "
                                                  "qu'avec "
                                                  "`enable_problem_impacts_states_change=1`.",
    'enable_flap_detection': "0 = aucune détection du flapping.",
    'flap_history': "Nombre de résultats regardés pour détecter le flapping.",
    'low_service_flap_threshold': "Pourcentage sous lequel le flapping d'un service cesse, quand "
                                  "le service n'a pas de seuil.",
    'high_service_flap_threshold': "Pourcentage au-dessus duquel le flapping d'un service "
                                   "commence, quand le service n'a pas de seuil.",
    'low_host_flap_threshold': "Pourcentage sous lequel le flapping d'un hôte cesse, quand son "
                               "`low_flap_threshold` vaut -1. Un hôte a par défaut son propre "
                               "seuil, 25.",
    'high_host_flap_threshold': "Pourcentage au-dessus duquel le flapping d'un hôte commence, "
                                "quand son `high_flap_threshold` vaut -1. Un hôte a par défaut "
                                "son propre seuil, 50.",

    # actions
    'enable_notifications': "0 = aucune notification.",
    'enable_event_handlers': "0 = aucun event handler.",
    'global_host_event_handler': "Event handler des hôtes qui n'ont pas le leur.",
    'global_service_event_handler': "Event handler des services qui n'ont pas le leur.",
    'no_event_handlers_during_downtimes': "1 = pas d'event handler pendant un downtime.",
    'obsess_over_hosts': "1 = lancer `ochp_command` après chaque check d'un hôte qui a "
                         "`obsess_over_host 1`.",
    'obsess_over_services': "1 = lancer `ocsp_command` après chaque check d'un service qui a "
                            "`obsess_over_service 1`.",
    'ochp_command': "Commande lancée par un reactionner après chaque check d'hôte.",
    'ocsp_command': "Commande lancée par un reactionner après chaque check de service.",
    'process_performance_data': "0 = ne garder, ni transmettre, aucune donnée de performance.",
    'host_perfdata_command': "Commande lancée par un reactionner après chaque check d'hôte qui a "
                             "des données de performance.",
    'service_perfdata_command': "Commande lancée par un reactionner après chaque check de "
                                "service qui a des données de performance.",

    # macros
    'enable_environment_macros': "1 = donner aussi les macros aux commandes dans leurs variables "
                                 "d'environnement (`NAGIOS_*`). Coûteux.",
    'illegal_macro_output_chars': "Caractères retirés de ce qu'écrivent les plugins et les "
                                  "utilisateurs, avant de le mettre dans une commande. Ils "
                                  "permettraient de lancer un programme. Vide = pas de filtre, "
                                  "avec un avertissement. Le `;` s'écrit `\\;`.",
    'illegal_object_name_chars': "Caractères refusés dans les noms d'objets.",
    'prefix': "Valeur de la macro `$PREFIX$`. Rien d'autre.",

    # reading of the configuration
    'conflict_policy': "Deux objets du même nom et du même `definition_order` : `loose` garde le "
                       "dernier lu, avec un avertissement ; `strict` refuse la configuration.",
    'disable_old_nagios_parameters_whining': "1 = ne plus avertir des paramètres Nagios "
                                             "abandonnés.",
    'use_regexp_matching': "1 = la configuration est refusée : cette fonction de Nagios n'existe "
                           "pas dans Shinken.",
    'use_timezone': "Fuseau horaire (`Europe/Paris`) de l'arbiter, et des autres daemons qui "
                    "n'ont pas le leur. En conteneur, préférer la variable `TZ`.",

    # logs
    'log_initial_states': "1 = écrire l'état de chaque objet au démarrage.",
    'log_notifications': "0 = ne pas écrire les notifications dans le journal.",
    'log_event_handlers': "0 = ne pas écrire les event handlers dans le journal.",
    'log_external_commands': "0 = ne pas écrire les commandes externes dans le journal.",
    'log_passive_checks': "0 = ne pas écrire les résultats passifs dans le journal.",
    'human_timestamp_log': "1 = dates lisibles dans les journaux de l'arbiter et des schedulers. "
                           "Les autres daemons gardent un horodatage Unix.",

    # external commands
    'check_external_commands': "0 = refuser toutes les commandes externes : Livestatus (donc "
                               "Thruk), tube, receiver. Les résultats passifs en font partie.",
    'command_file': "Tube nommé des commandes externes. Si l'arbiter ne charge aucun module "
                    "`named_pipe`, il en ajoute un avec ce chemin, et deux avertissements.",
    'allow_add_simple_poller': "1 = accepter la commande externe `ADD_SIMPLE_POLLER`, qui ajoute "
                               "un poller. Il reçoit les checks de son realm, mots de passe "
                               "compris.",

    # process of the arbiter
    'daemon_enabled': "0 = l'arbiter s'arrête aussitôt.",
    'shinken_user': "Compte de l'arbiter.",
    'shinken_group': "Groupe de l'arbiter.",
    'idontcareaboutsecurity': "1 = accepter de tourner sous le compte `root`. Refusé sinon.",
    'workdir': "Dossier de travail de l'arbiter. Créé s'il n'existe pas.",
    'lock_file': "Fichier qui contient le numéro du processus arbiter.",
    'modules_dir': "Dossier des modules, sur la machine de l'arbiter.",
    'use_local_log': "0 = l'arbiter n'écrit pas de fichier journal.",
    'local_log': "Fichier journal de l'arbiter.",
    'log_level': "Messages écrits par l'arbiter sur sa sortie : `DEBUG`, `INFO`, `WARNING`, "
                 "`ERROR` ou `CRITICAL`. Son fichier journal garde toujours INFO et plus : voir "
                 "[journaux](../../exploitation/08-logs.md).",
    'log_backup_count': "Nombre d'anciens journaux gardés, un par jour. 0 = tous.",
    'daemon_thread_pool_size': "Nombre de requêtes HTTP que l'arbiter sert en même temps.",
    'aggressive_memory_management': "1 = rendre régulièrement la mémoire libre au système "
                                    "(`malloc_trim` de la glibc).",
    'use_ssl': "1 = l'arbiter écoute en HTTPS. Vaut aussi pour les daemons déclarés sans "
               "`use_ssl`. Voir [sécurité](../../exploitation/09-securite.md).",
    'ca_cert': "Autorité qui a signé les certificats des daemons. Vide = les certificats ne sont "
               "pas vérifiés. Donner un chemin complet.",
    'server_cert': "Certificat de l'arbiter. Donner un chemin complet.",
    'server_key': "Clé privée du certificat de l'arbiter. Donner un chemin complet.",
    'shared_secret_file': "Fichier du secret partagé, pour l'arbiter. Vide = variable "
                          "`SHINKEN_SHARED_SECRET_FILE`, puis `/etc/shinken/shared_secret`, puis "
                          "`/var/lib/shinken/shared_secret`.",
    'http_allow_unauthenticated': "1 = l'arbiter répond aussi aux requêtes sans secret. "
                                  "Seulement le temps d'une migration.",

    # statistics
    'statsd_enabled': "1 = envoyer les statistiques de fonctionnement à un serveur StatsD.",
    'statsd_host': "Serveur StatsD, joint en IPv4.",
    'statsd_port': "Port UDP du serveur StatsD.",
    'statsd_prefix': "Début du nom des métriques. Ignoré si `statsd_pattern` est rempli.",
    'statsd_pattern': "Modèle du nom des métriques, avec `{name}` (nom du daemon), "
                      "`{service}` (type du daemon) et `{metric}`.",
    'statsd_interval': "Secondes entre deux envois. 1 au minimum.",
    'statsd_types': "Familles envoyées, séparées par des virgules : `system`, `object`, `queue`, "
                    "`perf`. Vide = toutes.",

    # discovery
    'runners_timeout': "Durée maximale, en secondes, d'un script de découverte "
                       "(`shinken-discovery`).",
    'strip_idname_fqdn': "1 = `shinken-discovery` retire le domaine du nom des machines "
                         "découvertes.",
}

# Default values that depend on the account or on the machine that runs the generator, or
# that need words.
CONFIG_ABSENT = {
    'shinken_user': 'compte courant',
    'shinken_group': 'groupe courant',
    'statsd_types': 'toutes',
}

# Accepted without a word, and read by nothing.
UNREAD_CONFIG = {
    'auto_reschedule_checks': '',
    'auto_rescheduling_interval': '',
    'auto_rescheduling_window': '',
    'broker_module': "Déclarer un objet [module](objet-module.md) et le nommer dans le broker.",
    'date_format': "Les macros de date ont un format fixe : voir [macros](macros.md).",
    'enable_embedded_perl': '',
    'use_embedded_perl_implicitly': '',
    'enable_predictive_host_dependency_checks': "Voir `cached_host_check_horizon`.",
    'enable_predictive_service_dependency_checks': "Voir `cached_service_check_horizon`.",
    'host_freshness_check_interval': "La fraîcheur est contrôlée toutes les 10 secondes.",
    'service_freshness_check_interval': "La fraîcheur est contrôlée toutes les 10 secondes.",
    'host_perfdata_file_processing_command': '',
    'host_perfdata_file_processing_interval': '',
    'service_perfdata_file_processing_command': '',
    'service_perfdata_file_processing_interval': '',
    'log_host_retries': "Les tentatives non confirmées (SOFT) sont toujours journalisées.",
    'log_service_retries': "Les tentatives non confirmées (SOFT) sont toujours journalisées.",
    'log_rotation_method': "Un journal par jour : voir `log_backup_count`.",
    'pack_distribution_file': "La répartition des hôtes entre schedulers n'est pas mémorisée. "
                              "Après un ajout d'hôtes, un hôte peut changer de scheduler. Il "
                              "perd son état si les schedulers n'ont pas le même fichier de "
                              "rétention.",
    'passive_host_checks_are_soft': '',
    'translate_passive_host_checks': '',
    'soft_state_dependencies': "Une dépendance regarde l'état courant du maître.",
    'use_true_regexp_matching': '',
    'webui_host': "Se règle dans le module [status-webui](parametres-modules.md).",
    'webui_port': "Se règle dans le module [status-webui](parametres-modules.md).",
    'webui_lock_file': '',
    'graceful_enabled': "Se règle dans [daemons/*.ini](options-daemons-ini.md) ; l'arbiter n'a "
                        "pas cette fonction.",
    'hard_ssl_name_check': "Se règle dans la déclaration de chaque daemon "
                           "([scheduler](objet-scheduler.md), etc.).",
    'http_backend': "Le serveur HTTP est toujours Cheroot.",
}

# Read, but only to add a module that this version does not have.
MISSING_MODULE_CONFIG = {
    'use_syslog': 'syslog',
    'host_perfdata_file': 'host_perfdata',
    'host_perfdata_file_mode': 'host_perfdata',
    'host_perfdata_file_template': 'host_perfdata',
    'service_perfdata_file': 'service_perfdata',
    'service_perfdata_file_mode': 'service_perfdata',
    'service_perfdata_file_template': 'service_perfdata',
    'state_retention_file': 'nagios_retention_file',
    'log_file': 'simple_log',
    'log_archive_path': 'simple_log',
    'status_file': 'status_dat',
    'object_cache_file': 'status_dat',
    'status_update_interval': 'status_dat',
}

# --------------------------------------------------------------------- daemons/*.ini

INI_DESCRIPTIONS = {
    'daemon_enabled': "0 = le daemon s'arrête aussitôt.",
    'host': "Adresse sur laquelle le daemon écoute. `0.0.0.0` = toutes.",
    'port': "Port TCP sur lequel le daemon écoute, le même que dans sa déclaration.",
    'workdir': "Dossier de travail. Les chemins relatifs partent de là. Créé s'il n'existe pas.",
    'pidfile': "Fichier qui contient le numéro du processus.",
    'modules_dir': "Dossier des modules.",
    'user': "Compte sous lequel le daemon tourne.",
    'group': "Groupe sous lequel le daemon tourne.",
    'idontcareaboutsecurity': "1 = accepter de tourner sous le compte `root`. Refusé sinon.",
    'use_local_log': "0 = pas de fichier journal.",
    'local_log': "Fichier journal.",
    'log_level': "Messages écrits sur la sortie du daemon : `DEBUG`, `INFO`, `WARNING`, "
                 "`ERROR` ou `CRITICAL`. Le fichier journal garde toujours INFO et plus : voir "
                 "[journaux](../../exploitation/08-logs.md).",
    'log_backup_count': "Nombre d'anciens journaux gardés, un par jour. 0 = tous.",
    'use_ssl': "1 = écouter en HTTPS. À régler aussi dans la déclaration du daemon. Voir "
               "[sécurité](../../exploitation/09-securite.md).",
    'ca_cert': "Autorité qui a signé les certificats des daemons. Vide = les certificats ne sont "
               "pas vérifiés. Donner un chemin complet.",
    'server_cert': "Certificat du daemon. Donner un chemin complet.",
    'server_key': "Clé privée du certificat. Donner un chemin complet.",
    'shared_secret_file': "Fichier du secret partagé. Vide = variable "
                          "`SHINKEN_SHARED_SECRET_FILE`, puis `/etc/shinken/shared_secret`, puis "
                          "`/var/lib/shinken/shared_secret`. Sans secret, le daemon ne répond "
                          "qu'à `/ping`.",
    'http_allow_unauthenticated': "1 = répondre aussi aux requêtes sans secret. Seulement le "
                                  "temps d'une migration.",
    'daemon_thread_pool_size': "Nombre de requêtes HTTP servies en même temps.",
    'max_queue_size': "Nombre d'événements en attente au-delà duquel un module externe bloqué est "
                      "tué et relancé. 0 = pas de limite.",
    'graceful_enabled': "1 = à chaque nouvelle configuration, et quand `harakiri_threshold` est "
                        "dépassé, le daemon laisse la place à un nouveau processus. À réserver à "
                        "un daemon lancé avec `-d`.",
    'graceful_timeout': "Secondes laissées au nouveau processus pour prendre la suite.",
    'aggressive_memory_management': "1 = rendre régulièrement la mémoire libre au système "
                                    "(`malloc_trim` de la glibc).",
}

INI_ABSENT = {
    'user': 'compte courant',
    'group': 'groupe courant',
    'max_queue_size': '`0`',
}

UNREAD_INI = {
    'spare': "Se règle dans la déclaration du daemon.",
    'http_backend': "Le serveur HTTP est toujours Cheroot.",
    'hard_ssl_name_check': "Se règle dans la déclaration du daemon.",
}

# --------------------------------------------------------------------------- modules

MODULES = [
    {
        'dir': 'livestatus',
        'type': 'livestatus',
        'daemon': 'broker',
        'file': 'livestatus.cfg',
        'text': "Répond aux requêtes de Thruk et des autres interfaces. Voir "
                "[Livestatus](../26-livestatus.md).",
        'params': [
            ('host', '`127.0.0.1`', "Adresse d'écoute. `*` = toutes. Livestatus n'authentifie "
                                    "personne : ne pas l'ouvrir hors du réseau de "
                                    "supervision."),
            ('port', '', "Port TCP. Sans valeur, ou `none` : pas d'écoute TCP."),
            ('socket', '', "Socket Unix. Sans valeur, ou `none` : pas de socket."),
            ('socket_mode', '`0660`', "Droits de la socket Unix, en octal."),
            ('allowed_hosts', '', "Adresses ou réseaux IPv4 et IPv6 acceptés, séparés par des "
                                  "virgules. Vide = tous. Une valeur invalide empêche le module "
                                  "de démarrer."),
            ('allow_commands', '`1`', "0 = refuser les commandes externes."),
            ('max_connections', '`200`', "Nombre maximal de connexions ouvertes."),
            ('max_request_size', '`1048576`', "Taille maximale d'une requête, en octets."),
            ('idle_timeout', '`300`', "Secondes sans activité avant de fermer une connexion."),
            ('max_wait_time', '`3600`', "Secondes d'attente au plus pour une requête avec "
                                        "`WaitTrigger`."),
            ('max_regex_length', '`2048`', "Longueur maximale d'une expression régulière dans un "
                                           "filtre."),
            ('service_authorization', '`loose`', "`loose` = un contact de l'hôte voit aussi ses "
                                                 "services. `strict` = il faut être contact du "
                                                 "service."),
            ('group_authorization', '`strict`', "`strict` = un groupe n'est montré qu'à un contact "
                                                "de tous ses membres. `loose` = un seul membre "
                                                "suffit."),
            ('require_authuser', '`0`', "1 = refuser une requête sans en-tête `AuthUser`. Pas "
                                        "avec Thruk, qui ne l'envoie pas."),
            ('query_cache', '`0`', "1 = garder le résultat des requêtes répétées."),
            ('pnp_path', '', "Dossier des graphiques PNP4Nagios, pour la colonne "
                             "`pnpgraph_present`."),
            ('modules', '', "Module qui garde l'historique : `logstore-sqlite` ou "
                            "`logstore-null`."),
            ('database_file, archive_path, max_logs_age', '',
             "Ancienne forme : paramètres de `logstore_sqlite`, lus quand `modules` ne donne aucun "
             "de ces deux modules. `database_file` est alors obligatoire."),
            ('debug', '', "Fichier où le module écrit aussi sa sortie standard et ses erreurs."),
        ],
    },
    {
        'dir': 'logstore_sqlite',
        'type': 'logstore_sqlite',
        'daemon': 'livestatus',
        'file': 'logstore-sqlite.cfg',
        'text': "Garde l'historique lu par la table `log` de Livestatus dans une base SQLite.",
        'params': [
            ('database_file', '`/var/lib/shinken/livestatus.db`', "Fichier de la base."),
            ('archive_path', 'dossier `archives` à côté de la base', "Dossier des bases "
                                                                     "archivées, une par jour."),
            ('max_logs_age', '`1y`', "Durée de conservation : un nombre, puis `d` (jours), `w` "
                                     "(semaines), `m` (31 jours) ou `y` (années). `0` = sans "
                                     "limite."),
            ('journal_mode', '`wal`', "Mode du journal SQLite : `wal`, `delete`, `truncate`, "
                                      "`persist`, `memory` ou `off`."),
            ('use_aggressive_sql', '`0`', "1 = traduire davantage de filtres en SQL."),
            ('read_only', '`0`', "1 = lire la base sans jamais y écrire."),
        ],
    },
    {
        'dir': 'logstore_null',
        'type': 'logstore_null',
        'daemon': 'livestatus',
        'file': 'logstore-null.cfg',
        'text': "Ne garde aucun historique : la table `log` de Livestatus est vide.",
        'params': [],
    },
    {
        'dir': 'named_pipe',
        'type': 'named_pipe',
        'daemon': 'arbiter, receiver',
        'file': 'named-pipe.cfg',
        'text': "Lit les commandes externes dans un tube nommé. Voir "
                "[commandes externes](../15-checks-passifs-commandes-externes.md).",
        'params': [
            ('command_file', '`/var/lib/shinken/nagios.cmd`', "Chemin du tube. Le module le "
                                                              "crée."),
        ],
    },
    {
        'dir': 'retention_pickle',
        'type': 'pickle_retention_file',
        'daemon': 'scheduler',
        'file': 'retention-pickle.cfg',
        'text': "Garde l'état entre deux démarrages du scheduler. Voir "
                "[rétention](../25-retention.md).",
        'params': [
            ('path', '`/var/lib/shinken/retention.dat`', "Fichier de rétention, le même pour "
                                                         "tous les schedulers."),
            ('pickle_protocol', '`2`', "Format d'écriture, de 2 au plus haut que connaît "
                                       "Python."),
        ],
    },
    {
        'dir': 'status_webui',
        'type': 'status_webui',
        'daemon': 'broker',
        'file': 'status-webui.cfg',
        'text': "Page d'état en lecture seule, `/api/status` (JSON) et `/healthz`. Voir "
                "[l'interface web](../03-interface-web.md).",
        'params': [
            ('host', '`127.0.0.1`', "Adresse d'écoute. La page n'a pas d'authentification."),
            ('port', '`8080`', "Port TCP."),
            ('health_max_brok_age', '`300`', "Secondes sans nouvelle d'un scheduler avant que "
                                             "`/healthz` réponde en erreur."),
        ],
    },
]

# Modules of the source tree that only serve as examples or for the tests.
EXAMPLE_MODULES = ('dummy_arbiter', 'dummy_broker', 'dummy_broker_external', 'dummy_poller',
                   'dummy_scheduler')

# --------------------------------------------------------------------------- variables

# (name, who reads it, default, text)
ENVIRONMENT = [
    ('TZ', 'tous les programmes', 'fuseau du système', "Fuseau horaire (`Europe/Paris`)."),
    ('SHINKEN_SHARED_SECRET_FILE', 'daemons, `shinken-secret`, conteneurs', '',
     "Fichier du secret partagé. L'option `shared_secret_file` passe avant."),
    ('SHINKEN_CONFIG', 'conteneurs, `shinken-reload`, `shinken-healthcheck`', '`/etc/shinken`',
     "Dossier de la configuration."),
    ('SHINKEN_DATA_DIR', 'conteneurs', '`/var/lib/shinken`',
     "Dossier où le conteneur crée le secret partagé, s'il n'y en a pas."),
    ('SHINKEN_CONTAINER_DNS', 'conteneurs', '`0` ; `1` dans `compose.yaml` et les quadlets',
     "1 = au démarrage, copier la configuration dans `SHINKEN_RUNTIME_CONFIG` et l'adapter : "
     "adresses des daemons, dossier des modules, adresses d'écoute. Les cinq variables "
     "suivantes ne servent que dans ce cas."),
    ('SHINKEN_RUNTIME_CONFIG', 'conteneurs, `shinken-healthcheck`', '`/tmp/shinken-config`',
     "Dossier de la configuration adaptée. Il est effacé à chaque démarrage."),
    ('SHINKEN_STATUS_WEBUI', 'conteneurs', '`0` ; `1` dans `compose.yaml` et les quadlets',
     "1 = ajouter le module `status-webui` aux brokers."),
    ('SHINKEN_MODULES_DIR', 'conteneurs', '`/usr/local/lib/shinken/modules`',
     "Dossier des modules, écrit dans la configuration de tous les daemons."),
    ('SHINKEN_LIVESTATUS_HOST', 'conteneurs', '`0.0.0.0`',
     "Adresse d'écoute de Livestatus dans le conteneur."),
    ('SHINKEN_STATUS_WEBUI_HOST', 'conteneurs', '`0.0.0.0`',
     "Adresse d'écoute de `status-webui` dans le conteneur."),
    ('SHINKEN_ROLE', '`shinken-healthcheck`', '',
     "Daemon à tester, quand la commande n'a pas d'argument."),
    ('SHINKEN_MAX_LOOP_AGE', '`shinken-healthcheck`', '`180`',
     "Secondes depuis le dernier tour de la boucle principale, au-delà desquelles le daemon est "
     "déclaré bloqué."),
    ('MALLOC_ARENA_MAX', 'scheduler', '`2` en conteneur et avec les paquets',
     "Nombre de réserves de mémoire libre de la bibliothèque C. Sans limite, la mémoire du "
     "scheduler grossit à chaque rechargement."),
    ('SHINKEN_SMB_PASSWORD', '`libexec/discovery/windows_shares_discovery_runner.py`', '',
     "Mot de passe Windows, pour ne pas l'écrire dans la ligne de commande."),
    ('SHINKEN_XEN_PASSWORD', '`libexec/link_xen_host_vm.py`', '',
     "Mot de passe Xen, pour ne pas l'écrire dans la ligne de commande."),
]

# ----------------------------------------------------------------- external commands

# How an argument is written, from the name of the parameter in ExternalCommandManager.
ARGUMENTS = {
    'host': '<hôte>',
    'service': '<hôte>;<service>',
    'hostgroup': "<groupe d'hôtes>",
    'servicegroup': '<groupe de services>',
    'contact': '<contact>',
    'contactgroup': '<groupe de contacts>',
    'timeperiod': '<période>',
    'check_timeperiod': '<période>',
    'notification_timeperiod': '<période>',
    'check_command': '<commande>',
    'event_handler_command': '<commande>',
    'author': '<auteur>',
    'comment': '<commentaire>',
    'sticky': '<sticky>',
    'notify': '<notify>',
    'persistent': '<persistent>',
    'start_time': '<début>',
    'end_time': '<fin>',
    'fixed': '<fixed>',
    'trigger_id': '<trigger_id>',
    'duration': '<durée>',
    'check_time': '<heure>',
    'notification_time': '<heure>',
    'check_attempts': '<nombre>',
    'notification_number': '<nombre>',
    'check_interval': '<minutes>',
    'comment_id': '<id>',
    'downtime_id': '<id>',
    'options': '<options>',
    'value': '<valeur>',
    'varname': '<macro>',
    'varvalue': '<valeur>',
    'status_code': '<code>',
    'return_code': '<code>',
    'plugin_output': '<sortie>',
    'son': '<hôte dépendant>',
    'father': '<hôte maître>',
    'realm_name': '<realm>',
    'poller_name': '<nom>',
    'address': '<adresse>',
    'port': '<port>',
}

ARGUMENT_LEGEND = [
    ('<sticky>', "`2` = l'acquittement tient jusqu'au retour à la normale. `1` ou `0` = il tombe "
                 "aussi quand l'état change (de WARNING à CRITICAL, par exemple)."),
    ('<notify>', "`1` = prévenir les contacts de l'acquittement."),
    ('<persistent>', "`1` = le commentaire reste après la fin de l'acquittement."),
    ('<début>, <fin>, <heure>', "Horodatage Unix, en secondes : `date +%s`, "
                                "`date -d '18:00' +%s`. Pour une commande `*_EXPIRE`, "
                                "`<fin>` à `0` = sans fin."),
    ('<fixed>', "`1` = le downtime dure de `<début>` à `<fin>`. `0` = flexible : il commence au "
                "premier problème entre `<début>` et `<fin>`, et dure `<durée>`."),
    ('<durée>', "En secondes. Sert seulement avec `<fixed>` à `0` ; mettre `0` sinon."),
    ('<trigger_id>', "Numéro d'un autre downtime : celui-ci commence en même temps que lui, "
                     "ou tout de suite si l'autre est déjà en cours. `0` = aucun."),
    ('<options>', "Somme de `1` (prévenir aussi les contacts des escalades), `2` (envoyer même "
                  "si les notifications sont désactivées ou hors période) et `4` (compter la "
                  "notification)."),
    ('<code>', "Service : `0` OK, `1` WARNING, `2` CRITICAL, `3` UNKNOWN. Hôte : `0` UP, les "
               "autres DOWN."),
    ('<sortie>', "Texte du résultat, puis `|` et les données de performance."),
    ('<macro>', "Nom de la macro personnalisée, avec son `_` : `_SEUIL`."),
    ('<commande>', "Nom d'une commande déclarée, puis ses arguments séparés par `!`."),
]


def _switches():
    """Return the texts of the commands made of a verb, a target and what is switched."""
    texts = {}

    def add(pair, name, text):
        texts[pair[0] + name] = "Désactive " + text
        texts[pair[1] + name] = "Réactive " + text

    enable = ('DISABLE_', 'ENABLE_')
    groups = [
        ('HOST_SVC_', None, "des services de l'hôte, sans toucher à l'hôte"),
        ('HOSTGROUP_HOST_', 'HOSTGROUP_PASSIVE_HOST_', "des hôtes du groupe"),
        ('HOSTGROUP_SVC_', 'HOSTGROUP_PASSIVE_SVC_', "des services des hôtes du groupe"),
        ('SERVICEGROUP_HOST_', 'SERVICEGROUP_PASSIVE_HOST_',
         "des hôtes qui ont un service dans le groupe"),
        ('SERVICEGROUP_SVC_', 'SERVICEGROUP_PASSIVE_SVC_', "des services du groupe"),
    ]
    for name, passive, target in groups:
        add(enable, name + 'CHECKS', "les checks actifs %s." % target)
        add(enable, name + 'NOTIFICATIONS', "les notifications %s." % target)
        if passive:
            add(enable, passive + 'CHECKS', "les résultats passifs %s." % target)
    for name, target in (('HOST', "de l'hôte"), ('SVC', "du service")):
        add(enable, name + '_CHECK', "les checks actifs %s." % target)
        add(enable, name + '_NOTIFICATIONS', "les notifications %s." % target)
        add(enable, name + '_EVENT_HANDLER', "l'event handler %s." % target)
        add(enable, name + '_FLAP_DETECTION', "la détection du flapping %s." % target)
        add(enable, 'PASSIVE_%s_CHECKS' % name, "les résultats passifs %s." % target)
        add(('STOP_OBSESSING_OVER_', 'START_OBSESSING_OVER_'), name,
            "`%s` pour cet objet." % ('ochp_command' if name == 'HOST' else 'ocsp_command'))
    for contact, target in (('CONTACT', "du contact"),
                            ('CONTACTGROUP', "des contacts du groupe")):
        add(enable, contact + '_HOST_NOTIFICATIONS', "les notifications d'hôte %s." % target)
        add(enable, contact + '_SVC_NOTIFICATIONS', "les notifications de service %s." % target)
    add(enable, 'HOST_AND_CHILD_NOTIFICATIONS',
        "les notifications de l'hôte et de ceux qui sont derrière lui (`parents`), à tous les "
        "niveaux. Pas celles des services.")
    add(enable, 'ALL_NOTIFICATIONS_BEYOND_HOST',
        "les notifications des hôtes qui sont derrière celui-ci (`parents`), à tous les niveaux, "
        "et de leurs services. Pas celles de l'hôte.")

    # The same switches as in shinken.cfg
    everywhere = "%s dans toute la supervision (`%s`)."
    for name, what, directive in (
            ('NOTIFICATIONS', "les notifications", 'enable_notifications'),
            ('EVENT_HANDLERS', "les event handlers", 'enable_event_handlers'),
            ('FLAP_DETECTION', "la détection du flapping", 'enable_flap_detection'),
            ('PERFORMANCE_DATA', "les données de performance", 'process_performance_data'),
            ('HOST_FRESHNESS_CHECKS', "le contrôle de fraîcheur des hôtes",
             'check_host_freshness'),
            ('SERVICE_FRESHNESS_CHECKS', "le contrôle de fraîcheur des services",
             'check_service_freshness')):
        add(enable, name, everywhere % (what, directive))
    for name, what in (('HOST', "d'hôtes"), ('SVC', "de services")):
        kind = 'host' if name == 'HOST' else 'service'
        add(('STOP_EXECUTING_', 'START_EXECUTING_'), name + '_CHECKS',
            everywhere % ("les checks actifs " + what, 'execute_%s_checks' % kind))
        add(('STOP_ACCEPTING_PASSIVE_', 'START_ACCEPTING_PASSIVE_'), name + '_CHECKS',
            everywhere % ("les résultats passifs " + what, 'accept_passive_%s_checks' % kind))
        add(('STOP_OBSESSING_OVER_', 'START_OBSESSING_OVER_'), name + '_CHECKS',
            everywhere % ("`%s`" % ('ochp_command' if name == 'HOST' else 'ocsp_command'),
                          'obsess_over_%ss' % kind))
    return texts


_SWITCHES = _switches()


def _switch(*words, but=None):
    """Take, from the switches, the commands whose name has one of the words, but not `but`."""
    names = [name for name in _SWITCHES
             if any(word in name for word in words) and not (but and but in name)]
    return {name: _SWITCHES.pop(name) for name in names}


# (title, introduction, {command: effect}), in the order of the page
COMMANDS = [
    ('Acquittements', "Un acquittement n'est accepté que si l'objet a un problème.", {
        'ACKNOWLEDGE_HOST_PROBLEM': "Acquitte le problème de l'hôte.",
        'ACKNOWLEDGE_SVC_PROBLEM': "Acquitte le problème du service.",
        'ACKNOWLEDGE_HOST_PROBLEM_EXPIRE': "Acquitte le problème de l'hôte jusqu'à `<fin>`.",
        'ACKNOWLEDGE_SVC_PROBLEM_EXPIRE': "Acquitte le problème du service jusqu'à `<fin>`.",
        'REMOVE_HOST_ACKNOWLEDGEMENT': "Retire l'acquittement de l'hôte.",
        'REMOVE_SVC_ACKNOWLEDGEMENT': "Retire l'acquittement du service.",
    }),
    ('Downtimes', '', {
        'SCHEDULE_HOST_DOWNTIME': "Pose un downtime sur l'hôte. Ses services ne sont pas "
                                  "marqués, mais leurs notifications ne partent plus.",
        'SCHEDULE_SVC_DOWNTIME': "Pose un downtime sur le service.",
        'SCHEDULE_HOST_SVC_DOWNTIME': "Pose un downtime sur chaque service de l'hôte, mais pas "
                                      "sur l'hôte.",
        'SCHEDULE_HOSTGROUP_HOST_DOWNTIME': "Pose un downtime sur chaque hôte du groupe.",
        'SCHEDULE_HOSTGROUP_SVC_DOWNTIME': "Pose un downtime sur chaque service des hôtes du "
                                           "groupe.",
        'SCHEDULE_SERVICEGROUP_HOST_DOWNTIME': "Pose un downtime sur chaque hôte qui a un service "
                                               "dans le groupe.",
        'SCHEDULE_SERVICEGROUP_SVC_DOWNTIME': "Pose un downtime sur chaque service du groupe.",
        'SCHEDULE_AND_PROPAGATE_HOST_DOWNTIME': "Pose un downtime sur l'hôte et sur ceux qui sont "
                                                "derrière lui (`parents`), à tous les niveaux.",
        'SCHEDULE_AND_PROPAGATE_TRIGGERED_HOST_DOWNTIME': "De même, mais les downtimes des hôtes "
                                                          "derrière lui commencent avec celui de "
                                                          "l'hôte.",
        'SCHEDULE_CONTACT_DOWNTIME': "Ne prévient plus le contact de `<début>` à `<fin>`.",
        'DEL_HOST_DOWNTIME': "Retire le downtime d'hôte de ce numéro.",
        'DEL_SVC_DOWNTIME': "Retire le downtime de service de ce numéro.",
        'DEL_CONTACT_DOWNTIME': "Retire le downtime de contact de ce numéro.",
        'DEL_ALL_HOST_DOWNTIMES': "Retire tous les downtimes de l'hôte.",
        'DEL_ALL_SVC_DOWNTIMES': "Retire tous les downtimes du service.",
    }),
    ('Commentaires', '', {
        'ADD_HOST_COMMENT': "Ajoute un commentaire à l'hôte.",
        'ADD_SVC_COMMENT': "Ajoute un commentaire au service.",
        'DEL_HOST_COMMENT': "Retire le commentaire d'hôte de ce numéro.",
        'DEL_SVC_COMMENT': "Retire le commentaire de service de ce numéro.",
        'DEL_ALL_HOST_COMMENTS': "Retire tous les commentaires de l'hôte.",
        'DEL_ALL_SVC_COMMENTS': "Retire tous les commentaires du service.",
    }),
    ('Résultats passifs', "Un résultat est ignoré si l'objet refuse les résultats passifs, ou si "
                          "l'horodatage de la commande est plus ancien que le dernier check. Un "
                          "horodatage dans le futur est remplacé par l'heure actuelle. Voir "
                          "[checks passifs](../15-checks-passifs-commandes-externes.md).", {
        'PROCESS_HOST_CHECK_RESULT': "Donne un résultat à l'hôte.",
        'PROCESS_SERVICE_CHECK_RESULT': "Donne un résultat au service.",
        'PROCESS_HOST_OUTPUT': "Change la sortie de l'hôte, sans changer son état. En état "
                               "SOFT, compte pour une tentative.",
        'PROCESS_SERVICE_OUTPUT': "Change la sortie du service, sans changer son état. En état "
                                  "SOFT, compte pour une tentative.",
    }),
    ('Lancer un check', '', {
        'SCHEDULE_HOST_CHECK': "Avance ou retarde le prochain check de l'hôte à `<heure>`. Sans "
                               "effet si ses checks actifs sont désactivés.",
        'SCHEDULE_SVC_CHECK': "Avance ou retarde le prochain check du service à `<heure>`. Sans "
                              "effet si ses checks actifs sont désactivés.",
        'SCHEDULE_HOST_SVC_CHECKS': "De même pour chaque service de l'hôte.",
        'SCHEDULE_FORCED_HOST_CHECK': "Lance un check de l'hôte à `<heure>`, même hors de "
                                      "`check_period` ou checks désactivés.",
        'SCHEDULE_FORCED_SVC_CHECK': "Lance un check du service à `<heure>`, même hors de "
                                     "`check_period` ou checks désactivés.",
        'SCHEDULE_FORCED_HOST_SVC_CHECKS': "De même pour chaque service de l'hôte.",
    }),
    ('Notifications', '', dict({
        'SEND_CUSTOM_HOST_NOTIFICATION': "Prévient tout de suite les contacts de l'hôte.",
        'SEND_CUSTOM_SVC_NOTIFICATION': "Prévient tout de suite les contacts du service.",
        'DELAY_HOST_NOTIFICATION': "Repousse à `<heure>` la prochaine notification de problème de "
                                   "l'hôte. Une heure passée est refusée.",
        'DELAY_SVC_NOTIFICATION': "Repousse à `<heure>` la prochaine notification de problème du "
                                  "service. Une heure passée est refusée.",
        'SET_HOST_NOTIFICATION_NUMBER': "Change le numéro de la dernière notification de l'hôte, "
                                        "dont dépendent les escalades.",
        'SET_SVC_NOTIFICATION_NUMBER': "Change le numéro de la dernière notification du service, "
                                       "dont dépendent les escalades.",
    }, **_switch('_NOTIFICATIONS'))),
    ('Checks actifs, passifs et fraîcheur', '', _switch('_CHECK', but='_OBSESSING_')),
    ('Event handlers, flapping, données de performance et OCHP/OCSP', '', dict({
        'LAUNCH_HOST_EVENT_HANDLER': "Lance l'event handler de l'hôte, même désactivé.",
        'LAUNCH_SVC_EVENT_HANDLER': "Lance l'event handler du service, même désactivé.",
        'DISABLE_SERVICE_FLAP_DETECTION': "Comme `DISABLE_SVC_FLAP_DETECTION`.",
    }, **_switch('_EVENT_HANDLER', '_FLAP_DETECTION', '_PERFORMANCE_DATA', '_OBSESSING_'))),
    ('Changer un réglage', "Le changement dure jusqu'au prochain rechargement de la "
                           "configuration, et au-delà si un module de rétention le garde (voir "
                           "[rétention](../25-retention.md)). "
                           "Il n'est jamais écrit dans les fichiers de configuration.", {
        'CHANGE_HOST_CHECK_COMMAND': "Change `check_command` de l'hôte.",
        'CHANGE_SVC_CHECK_COMMAND': "Change `check_command` du service.",
        'CHANGE_HOST_EVENT_HANDLER': "Change `event_handler` de l'hôte.",
        'CHANGE_SVC_EVENT_HANDLER': "Change `event_handler` du service.",
        'CHANGE_GLOBAL_HOST_EVENT_HANDLER': "Change `global_host_event_handler`.",
        'CHANGE_GLOBAL_SVC_EVENT_HANDLER': "Change `global_service_event_handler`.",
        'CHANGE_HOST_CHECK_TIMEPERIOD': "Change `check_period` de l'hôte.",
        'CHANGE_SVC_CHECK_TIMEPERIOD': "Change `check_period` du service.",
        'CHANGE_HOST_NOTIFICATION_TIMEPERIOD': "Change `notification_period` de l'hôte. "
                                               "Un problème qui attendait l'ancienne période "
                                               "suit la nouvelle.",
        'CHANGE_SVC_NOTIFICATION_TIMEPERIOD': "Change `notification_period` du service. Un "
                                              "problème qui attendait l'ancienne période suit "
                                              "la nouvelle.",
        'CHANGE_CONTACT_HOST_NOTIFICATION_TIMEPERIOD': "Change `host_notification_period` du "
                                                       "contact.",
        'CHANGE_CONTACT_SVC_NOTIFICATION_TIMEPERIOD': "Change `service_notification_period` du "
                                                      "contact.",
        'CHANGE_NORMAL_HOST_CHECK_INTERVAL': "Change `check_interval` de l'hôte.",
        'CHANGE_NORMAL_SVC_CHECK_INTERVAL': "Change `check_interval` du service.",
        'CHANGE_RETRY_HOST_CHECK_INTERVAL': "Change `retry_interval` de l'hôte.",
        'CHANGE_RETRY_SVC_CHECK_INTERVAL': "Change `retry_interval` du service.",
        'CHANGE_MAX_HOST_CHECK_ATTEMPTS': "Change `max_check_attempts` de l'hôte. 1 au minimum.",
        'CHANGE_MAX_SVC_CHECK_ATTEMPTS': "Change `max_check_attempts` du service. 1 au minimum.",
        'CHANGE_CUSTOM_HOST_VAR': "Change une macro personnalisée de l'hôte.",
        'CHANGE_CUSTOM_SVC_VAR': "Change une macro personnalisée du service.",
        'CHANGE_CUSTOM_CONTACT_VAR': "Change une macro personnalisée du contact.",
        'CHANGE_SVC_MODATTR': "Change `modified_attributes`. `0` annule tout ce que les commandes "
                              "externes ont changé : le service retrouve sa configuration. Plus "
                              "finement, un bit remis à 0 rend au réglage sa valeur de la "
                              "configuration, un bit mis à 1 inverse le réglage : `1` "
                              "notifications, `2` checks actifs, `4` résultats passifs, `8` event "
                              "handler, `16` flapping, `64` données de performance, `128` "
                              "`obsess_over_service`, `8192` fraîcheur.",
        'CHANGE_HOST_MODATTR': "De même pour l'hôte (`128` : `obsess_over_host`).",
        'CHANGE_CONTACT_MODATTR': "Change seulement la valeur enregistrée. Aucun réglage du "
                                  "contact ne change.",
        'CHANGE_CONTACT_MODHATTR': "Change seulement la valeur enregistrée. Aucun réglage du "
                                   "contact ne change.",
        'CHANGE_CONTACT_MODSATTR': "Change seulement la valeur enregistrée. Aucun réglage du "
                                   "contact ne change.",
        'ADD_SIMPLE_HOST_DEPENDENCY': "Fait dépendre un hôte d'un autre, jusqu'au prochain "
                                      "rechargement de la configuration.",
        'DEL_HOST_DEPENDENCY': "Retire la dépendance d'un hôte envers un autre, jusqu'au prochain "
                               "rechargement de la configuration.",
    }),
    ('Shinken lui-même', '', {
        'RESTART_PROGRAM': "Lance la commande nommée `restart-shinken`. L'arbiter écrit une "
                           "erreur si elle n'existe pas.",
        'RESTART_PROCESS': "Comme `RESTART_PROGRAM`. C'est le nom qu'envoie Thruk.",
        'RELOAD_CONFIG': "Lance la commande nommée `reload-shinken`. L'arbiter écrit une erreur "
                         "si elle n'existe pas.",
        'SAVE_STATE_INFORMATION': "Sauvegarde l'état tout de suite, par le module de rétention.",
        'ADD_SIMPLE_POLLER': "Ajoute un poller au realm. Refusée sans `allow_add_simple_poller=1` "
                             "dans [shinken.cfg](directives-shinken-cfg.md).",
    }),
]
assert not _SWITCHES, _SWITCHES

# ---------------------------------------------------------------------------- macros

GLOBAL_MACROS = {
    'LONGDATETIME': "Date et heure : `Mon 04 Jan 14:05:09 CET 2027`.",
    'SHORTDATETIME': "Date et heure : `04-01-2027 14:05:09`.",
    'DATE': "Date : `04-01-2027`.",
    'TIME': "Heure : `14:05:09`.",
    'TIMET': "Horodatage Unix, en secondes.",
    'PROCESSSTARTTIME': "Heure où le scheduler a chargé sa configuration (démarrage ou "
                        "rechargement), en horodatage Unix.",
    'EVENTSTARTTIME': "Identique à `$PROCESSSTARTTIME$`.",
    'TOTALHOSTSUP': "Nombre d'hôtes UP.",
    'TOTALHOSTSDOWN': "Nombre d'hôtes DOWN.",
    'TOTALHOSTSUNREACHABLE': "Nombre d'hôtes UNREACHABLE.",
    'TOTALHOSTSDOWNUNHANDLED': "Nombre d'hôtes DOWN, ni acquittés, ni en downtime.",
    'TOTALHOSTSUNREACHABLEUNHANDLED': "Nombre d'hôtes UNREACHABLE, ni acquittés, ni en downtime.",
    'TOTALHOSTPROBLEMS': "Nombre de problèmes d'hôtes.",
    'TOTALHOSTPROBLEMSUNHANDLED': "Nombre de problèmes d'hôtes, ni acquittés, ni en downtime.",
    'TOTALSERVICESOK': "Nombre de services OK.",
    'TOTALSERVICESWARNING': "Nombre de services WARNING.",
    'TOTALSERVICESCRITICAL': "Nombre de services CRITICAL.",
    'TOTALSERVICESUNKNOWN': "Nombre de services UNKNOWN.",
    'TOTALSERVICESWARNINGUNHANDLED': "Nombre de services WARNING, ni acquittés, ni en downtime.",
    'TOTALSERVICESCRITICALUNHANDLED': "Nombre de services CRITICAL, ni acquittés, ni en "
                                      "downtime.",
    'TOTALSERVICESUNKNOWNUNHANDLED': "Nombre de services UNKNOWN, ni acquittés, ni en downtime.",
    'TOTALSERVICEPROBLEMS': "Nombre de problèmes de services.",
    'TOTALSERVICEPROBLEMSUNHANDLED': "Nombre de problèmes de services, ni acquittés, ni en "
                                     "downtime.",
    'PREFIX': "Directive `prefix` de shinken.cfg.",
    'COMMANDFILE': "Directive `command_file` de shinken.cfg.",
}

NOTIFICATION_MACROS = {
    'NOTIFICATIONTYPE': "`PROBLEM`, `RECOVERY`, `ACKNOWLEDGEMENT`, `CUSTOM`, `FLAPPINGSTART`, "
                        "`FLAPPINGSTOP`, `FLAPPINGDISABLED`, `DOWNTIMESTART`, `DOWNTIMEEND` ou "
                        "`DOWNTIMECANCELLED`.",
    'NOTIFICATIONRECIPIENTS': "Nom du contact prévenu.",
    'NOTIFICATIONISESCALATED': "`True` si une escalade s'applique, sinon `False`.",
    'NOTIFICATIONAUTHOR': "Auteur de l'acquittement ou de la notification manuelle.",
    'NOTIFICATIONAUTHORNAME': "`contact_name` de l'auteur. Vide si `$NOTIFICATIONAUTHOR$` n'est ni "
                              "le nom ni l'alias d'un contact.",
    'NOTIFICATIONAUTHORALIAS': "`alias` de l'auteur, dans le même cas.",
    'NOTIFICATIONCOMMENT': "Commentaire de l'acquittement ou de la notification manuelle.",
    'HOSTNOTIFICATIONNUMBER': "Numéro de la notification pour ce problème d'hôte.",
    'HOSTNOTIFICATIONID': "Identifiant unique de la notification.",
    'SERVICENOTIFICATIONNUMBER': "Numéro de la notification pour ce problème de service.",
    'SERVICENOTIFICATIONID': "Identifiant unique de la notification.",
}

# Where the value of a macro of an object comes from, when it is not one of its directives.
MACRO_SOURCES = {
    'state': "État : `UP`, `DOWN`, `UNREACHABLE`, ou `OK`, `WARNING`, `CRITICAL`, `UNKNOWN`.",
    'state_id': "État, en nombre. Hôte : 0 UP, 1 DOWN, 2 UNREACHABLE. Service : 0 à 3.",
    'state_type': "`SOFT` (pas encore confirmé) ou `HARD` (confirmé).",
    'last_state': "État précédent.",
    'last_state_id': "État précédent, en nombre.",
    'attempt': "Numéro de l'essai en cours.",
    'current_event_id': "Identifiant du dernier changement d'état.",
    'last_event_id': "Identifiant du changement d'état précédent.",
    'current_problem_id': "Identifiant du problème en cours. 0 = aucun.",
    'last_problem_id': "Identifiant du problème précédent.",
    'latency': "Retard du dernier check, en secondes.",
    'execution_time': "Durée du dernier check, en secondes.",
    'get_duration': "Temps passé dans l'état : `01h 05m 09s`.",
    'get_duration_sec': "Temps passé dans l'état, en secondes.",
    'get_downtime': "Nombre de downtimes en cours.",
    'percent_state_change': "Pourcentage de changements d'état, pour le flapping.",
    'get_groupname': "Premier groupe de l'objet.",
    'get_groupnames': "Tous les groupes de l'objet, séparés par des virgules.",
    'last_chk': "Horodatage du dernier check.",
    'last_state_change': "Horodatage du dernier changement d'état.",
    'last_time_up': "Horodatage du dernier état UP.",
    'last_time_down': "Horodatage du dernier état DOWN.",
    'last_time_unreachable': "Horodatage du dernier état UNREACHABLE.",
    'last_time_ok': "Horodatage du dernier état OK.",
    'last_time_warning': "Horodatage du dernier état WARNING.",
    'last_time_critical': "Horodatage du dernier état CRITICAL.",
    'last_time_unknown': "Horodatage du dernier état UNKNOWN.",
    'output': "Première ligne de la sortie du check.",
    'long_output': "Lignes suivantes de la sortie du check, séparées par `\\n`.",
    'perf_data': "Données de performance du dernier check.",
    'last_perf_data': "Données de performance du check précédent.",
    'get_check_command': "Commande de check.",
    'get_ack_author_name': "Auteur de l'acquittement en cours.",
    'get_ack_comment': "Commentaire de l'acquittement en cours.",
    'get_realm': "Realm de l'hôte.",
    'get_total_services': "Nombre de services de l'hôte.",
    'get_total_services_ok': "Nombre de services OK de l'hôte.",
    'get_total_services_warning': "Nombre de services WARNING de l'hôte.",
    'get_total_services_critical': "Nombre de services CRITICAL de l'hôte.",
    'get_total_services_unknown': "Nombre de services UNKNOWN de l'hôte.",
    'get_status': "État, pour `business_rule_output_template`.",
    'get_short_status': "État sur une lettre, pour `business_rule_output_template`. Hôte : `U`, "
                        "`D`, `N`. Service : `O`, `W`, `C`, `U`.",
    'get_full_name': "Nom de l'hôte, ou `hôte/service`.",
    'get_members': "Membres du groupe, séparés par des virgules.",
}
