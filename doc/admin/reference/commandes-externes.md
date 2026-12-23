<!-- Page générée par doc/tools/gen_reference.py : ne pas la modifier à la main. Les textes sont dans doc/tools/reference_texts.py. -->

# Commandes externes

Une commande externe s'écrit `[<horodatage>] COMMANDE;argument;argument`. Elle arrive par Livestatus (`COMMAND [...]`), par le tube nommé `nagios.cmd` ou par Thruk : voir [checks passifs et commandes externes](../15-checks-passifs-commandes-externes.md).

Un nom d'hôte, de service ou de groupe s'écrit comme dans la configuration, majuscules comprises. Un `;` s'écrit `\;`, sauf dans le dernier argument.

Une commande refusée est écrite dans le journal du daemon qui la lit : « Unknown external command » (nom inconnu), « Malformed external command » (forme incorrecte), ou « is ignored: it has a missing argument, or the name of an unknown object ».

## Arguments

| Argument | Valeur |
|---|---|
| `<sticky>` | `2` = l'acquittement tient jusqu'au retour à la normale. `1` ou `0` = il tombe aussi quand l'état change (de WARNING à CRITICAL, par exemple). |
| `<notify>` | `1` = prévenir les contacts de l'acquittement. |
| `<persistent>` | `1` = le commentaire reste après la fin de l'acquittement. |
| `<début>`, `<fin>`, `<heure>` | Horodatage Unix, en secondes : `date +%s`, `date -d '18:00' +%s`. Pour une commande `*_EXPIRE`, `<fin>` à `0` = sans fin. |
| `<fixed>` | `1` = le downtime dure de `<début>` à `<fin>`. `0` = flexible : il commence au premier problème entre `<début>` et `<fin>`, et dure `<durée>`. |
| `<durée>` | En secondes. Sert seulement avec `<fixed>` à `0` ; mettre `0` sinon. |
| `<trigger_id>` | Numéro d'un autre downtime : celui-ci commence en même temps que lui, ou tout de suite si l'autre est déjà en cours. `0` = aucun. |
| `<options>` | Somme de `1` (prévenir aussi les contacts des escalades), `2` (envoyer même si les notifications sont désactivées ou hors période) et `4` (compter la notification). |
| `<code>` | Code retour de plugin. Service : `0` OK, `1` WARNING, `2` CRITICAL, `3` UNKNOWN. Hôte : `0` ou `1` UP, `2` ou `3` DOWN (`1` = DOWN avec `use_aggressive_host_checking=1`). |
| `<sortie>` | Texte du résultat, puis `\|` et les données de performance. |
| `<macro>` | Nom de la macro personnalisée, avec son `_` : `_SEUIL`. |
| `<commande>` | Nom d'une commande déclarée, puis ses arguments séparés par `!`. |

## Acquittements

Un acquittement n'est accepté que si l'objet a un problème.

| Commande | Arguments | Effet |
|---|---|---|
| `ACKNOWLEDGE_HOST_PROBLEM` | `<hôte>;<sticky>;<notify>;<persistent>;<auteur>;<commentaire>` | Acquitte le problème de l'hôte. |
| `ACKNOWLEDGE_SVC_PROBLEM` | `<hôte>;<service>;<sticky>;<notify>;<persistent>;<auteur>;<commentaire>` | Acquitte le problème du service. |
| `ACKNOWLEDGE_HOST_PROBLEM_EXPIRE` | `<hôte>;<sticky>;<notify>;<persistent>;<fin>;<auteur>;<commentaire>` | Acquitte le problème de l'hôte jusqu'à `<fin>`. |
| `ACKNOWLEDGE_SVC_PROBLEM_EXPIRE` | `<hôte>;<service>;<sticky>;<notify>;<persistent>;<fin>;<auteur>;<commentaire>` | Acquitte le problème du service jusqu'à `<fin>`. |
| `REMOVE_HOST_ACKNOWLEDGEMENT` | `<hôte>` | Retire l'acquittement de l'hôte. |
| `REMOVE_SVC_ACKNOWLEDGEMENT` | `<hôte>;<service>` | Retire l'acquittement du service. |

## Downtimes

| Commande | Arguments | Effet |
|---|---|---|
| `SCHEDULE_HOST_DOWNTIME` | `<hôte>;<début>;<fin>;<fixed>;<trigger_id>;<durée>;<auteur>;<commentaire>` | Pose un downtime sur l'hôte. Ses services ne sont pas marqués, mais leurs notifications ne partent plus. |
| `SCHEDULE_SVC_DOWNTIME` | `<hôte>;<service>;<début>;<fin>;<fixed>;<trigger_id>;<durée>;<auteur>;<commentaire>` | Pose un downtime sur le service. |
| `SCHEDULE_HOST_SVC_DOWNTIME` | `<hôte>;<début>;<fin>;<fixed>;<trigger_id>;<durée>;<auteur>;<commentaire>` | Pose un downtime sur chaque service de l'hôte, mais pas sur l'hôte. |
| `SCHEDULE_HOSTGROUP_HOST_DOWNTIME` | `<groupe d'hôtes>;<début>;<fin>;<fixed>;<trigger_id>;<durée>;<auteur>;<commentaire>` | Pose un downtime sur chaque hôte du groupe. |
| `SCHEDULE_HOSTGROUP_SVC_DOWNTIME` | `<groupe d'hôtes>;<début>;<fin>;<fixed>;<trigger_id>;<durée>;<auteur>;<commentaire>` | Pose un downtime sur chaque service des hôtes du groupe. |
| `SCHEDULE_SERVICEGROUP_HOST_DOWNTIME` | `<groupe de services>;<début>;<fin>;<fixed>;<trigger_id>;<durée>;<auteur>;<commentaire>` | Pose un downtime sur chaque hôte qui a un service dans le groupe. |
| `SCHEDULE_SERVICEGROUP_SVC_DOWNTIME` | `<groupe de services>;<début>;<fin>;<fixed>;<trigger_id>;<durée>;<auteur>;<commentaire>` | Pose un downtime sur chaque service du groupe. |
| `SCHEDULE_AND_PROPAGATE_HOST_DOWNTIME` | `<hôte>;<début>;<fin>;<fixed>;<trigger_id>;<durée>;<auteur>;<commentaire>` | Pose un downtime sur l'hôte et sur ceux qui sont derrière lui (`parents`), à tous les niveaux. |
| `SCHEDULE_AND_PROPAGATE_TRIGGERED_HOST_DOWNTIME` | `<hôte>;<début>;<fin>;<fixed>;<trigger_id>;<durée>;<auteur>;<commentaire>` | De même, mais les downtimes des hôtes derrière lui commencent avec celui de l'hôte. |
| `SCHEDULE_CONTACT_DOWNTIME` | `<contact>;<début>;<fin>;<auteur>;<commentaire>` | Ne prévient plus le contact de `<début>` à `<fin>`. |
| `DEL_HOST_DOWNTIME` | `<id>` | Retire le downtime d'hôte de ce numéro. |
| `DEL_SVC_DOWNTIME` | `<id>` | Retire le downtime de service de ce numéro. |
| `DEL_CONTACT_DOWNTIME` | `<id>` | Retire le downtime de contact de ce numéro. |
| `DEL_ALL_HOST_DOWNTIMES` | `<hôte>` | Retire tous les downtimes de l'hôte. |
| `DEL_ALL_SVC_DOWNTIMES` | `<hôte>;<service>` | Retire tous les downtimes du service. |

## Commentaires

| Commande | Arguments | Effet |
|---|---|---|
| `ADD_HOST_COMMENT` | `<hôte>;<persistent>;<auteur>;<commentaire>` | Ajoute un commentaire à l'hôte. |
| `ADD_SVC_COMMENT` | `<hôte>;<service>;<persistent>;<auteur>;<commentaire>` | Ajoute un commentaire au service. |
| `DEL_HOST_COMMENT` | `<id>` | Retire le commentaire d'hôte de ce numéro. |
| `DEL_SVC_COMMENT` | `<id>` | Retire le commentaire de service de ce numéro. |
| `DEL_ALL_HOST_COMMENTS` | `<hôte>` | Retire tous les commentaires de l'hôte. |
| `DEL_ALL_SVC_COMMENTS` | `<hôte>;<service>` | Retire tous les commentaires du service. |

## Résultats passifs

Un résultat est ignoré si l'objet refuse les résultats passifs, ou si l'horodatage de la commande est plus ancien que le dernier check. Un horodatage dans le futur est remplacé par l'heure actuelle. Voir [checks passifs](../15-checks-passifs-commandes-externes.md).

| Commande | Arguments | Effet |
|---|---|---|
| `PROCESS_HOST_CHECK_RESULT` | `<hôte>;<code>;<sortie>` | Donne un résultat à l'hôte. |
| `PROCESS_SERVICE_CHECK_RESULT` | `<hôte>;<service>;<code>;<sortie>` | Donne un résultat au service. |
| `PROCESS_HOST_OUTPUT` | `<hôte>;<sortie>` | Change la sortie de l'hôte, sans changer son état. En état SOFT, compte pour une tentative. |
| `PROCESS_SERVICE_OUTPUT` | `<hôte>;<service>;<sortie>` | Change la sortie du service, sans changer son état. En état SOFT, compte pour une tentative. |

## Lancer un check

| Commande | Arguments | Effet |
|---|---|---|
| `SCHEDULE_HOST_CHECK` | `<hôte>;<heure>` | Avance ou retarde le prochain check de l'hôte à `<heure>`. Sans effet si ses checks actifs sont désactivés. |
| `SCHEDULE_SVC_CHECK` | `<hôte>;<service>;<heure>` | Avance ou retarde le prochain check du service à `<heure>`. Sans effet si ses checks actifs sont désactivés. |
| `SCHEDULE_HOST_SVC_CHECKS` | `<hôte>;<heure>` | De même pour chaque service de l'hôte. |
| `SCHEDULE_FORCED_HOST_CHECK` | `<hôte>;<heure>` | Lance un check de l'hôte à `<heure>`, même hors de `check_period` ou checks désactivés. |
| `SCHEDULE_FORCED_SVC_CHECK` | `<hôte>;<service>;<heure>` | Lance un check du service à `<heure>`, même hors de `check_period` ou checks désactivés. |
| `SCHEDULE_FORCED_HOST_SVC_CHECKS` | `<hôte>;<heure>` | De même pour chaque service de l'hôte. |

## Notifications

| Commande | Arguments | Effet |
|---|---|---|
| `SEND_CUSTOM_HOST_NOTIFICATION` | `<hôte>;<options>;<auteur>;<commentaire>` | Prévient tout de suite les contacts de l'hôte. |
| `SEND_CUSTOM_SVC_NOTIFICATION` | `<hôte>;<service>;<options>;<auteur>;<commentaire>` | Prévient tout de suite les contacts du service. |
| `DELAY_HOST_NOTIFICATION` | `<hôte>;<heure>` | Repousse à `<heure>` la prochaine notification de problème de l'hôte. Une heure passée est refusée. |
| `DELAY_SVC_NOTIFICATION` | `<hôte>;<service>;<heure>` | Repousse à `<heure>` la prochaine notification de problème du service. Une heure passée est refusée. |
| `SET_HOST_NOTIFICATION_NUMBER` | `<hôte>;<nombre>` | Change le numéro de la dernière notification de l'hôte, dont dépendent les escalades. |
| `SET_SVC_NOTIFICATION_NUMBER` | `<hôte>;<service>;<nombre>` | Change le numéro de la dernière notification du service, dont dépendent les escalades. |
| `DISABLE_HOST_SVC_NOTIFICATIONS` | `<hôte>` | Désactive les notifications des services de l'hôte, sans toucher à l'hôte. |
| `ENABLE_HOST_SVC_NOTIFICATIONS` | `<hôte>` | Réactive les notifications des services de l'hôte, sans toucher à l'hôte. |
| `DISABLE_HOSTGROUP_HOST_NOTIFICATIONS` | `<groupe d'hôtes>` | Désactive les notifications des hôtes du groupe. |
| `ENABLE_HOSTGROUP_HOST_NOTIFICATIONS` | `<groupe d'hôtes>` | Réactive les notifications des hôtes du groupe. |
| `DISABLE_HOSTGROUP_SVC_NOTIFICATIONS` | `<groupe d'hôtes>` | Désactive les notifications des services des hôtes du groupe. |
| `ENABLE_HOSTGROUP_SVC_NOTIFICATIONS` | `<groupe d'hôtes>` | Réactive les notifications des services des hôtes du groupe. |
| `DISABLE_SERVICEGROUP_HOST_NOTIFICATIONS` | `<groupe de services>` | Désactive les notifications des hôtes qui ont un service dans le groupe. |
| `ENABLE_SERVICEGROUP_HOST_NOTIFICATIONS` | `<groupe de services>` | Réactive les notifications des hôtes qui ont un service dans le groupe. |
| `DISABLE_SERVICEGROUP_SVC_NOTIFICATIONS` | `<groupe de services>` | Désactive les notifications des services du groupe. |
| `ENABLE_SERVICEGROUP_SVC_NOTIFICATIONS` | `<groupe de services>` | Réactive les notifications des services du groupe. |
| `DISABLE_HOST_NOTIFICATIONS` | `<hôte>` | Désactive les notifications de l'hôte. |
| `ENABLE_HOST_NOTIFICATIONS` | `<hôte>` | Réactive les notifications de l'hôte. |
| `DISABLE_SVC_NOTIFICATIONS` | `<hôte>;<service>` | Désactive les notifications du service. |
| `ENABLE_SVC_NOTIFICATIONS` | `<hôte>;<service>` | Réactive les notifications du service. |
| `DISABLE_CONTACT_HOST_NOTIFICATIONS` | `<contact>` | Désactive les notifications d'hôte du contact. |
| `ENABLE_CONTACT_HOST_NOTIFICATIONS` | `<contact>` | Réactive les notifications d'hôte du contact. |
| `DISABLE_CONTACT_SVC_NOTIFICATIONS` | `<contact>` | Désactive les notifications de service du contact. |
| `ENABLE_CONTACT_SVC_NOTIFICATIONS` | `<contact>` | Réactive les notifications de service du contact. |
| `DISABLE_CONTACTGROUP_HOST_NOTIFICATIONS` | `<groupe de contacts>` | Désactive les notifications d'hôte des contacts du groupe. |
| `ENABLE_CONTACTGROUP_HOST_NOTIFICATIONS` | `<groupe de contacts>` | Réactive les notifications d'hôte des contacts du groupe. |
| `DISABLE_CONTACTGROUP_SVC_NOTIFICATIONS` | `<groupe de contacts>` | Désactive les notifications de service des contacts du groupe. |
| `ENABLE_CONTACTGROUP_SVC_NOTIFICATIONS` | `<groupe de contacts>` | Réactive les notifications de service des contacts du groupe. |
| `DISABLE_HOST_AND_CHILD_NOTIFICATIONS` | `<hôte>` | Désactive les notifications de l'hôte et de ceux qui sont derrière lui (`parents`), à tous les niveaux. Pas celles des services. |
| `ENABLE_HOST_AND_CHILD_NOTIFICATIONS` | `<hôte>` | Réactive les notifications de l'hôte et de ceux qui sont derrière lui (`parents`), à tous les niveaux. Pas celles des services. |
| `DISABLE_ALL_NOTIFICATIONS_BEYOND_HOST` | `<hôte>` | Désactive les notifications des hôtes qui sont derrière celui-ci (`parents`), à tous les niveaux, et de leurs services. Pas celles de l'hôte. |
| `ENABLE_ALL_NOTIFICATIONS_BEYOND_HOST` | `<hôte>` | Réactive les notifications des hôtes qui sont derrière celui-ci (`parents`), à tous les niveaux, et de leurs services. Pas celles de l'hôte. |
| `DISABLE_NOTIFICATIONS` |   | Désactive les notifications dans toute la supervision (`enable_notifications`). |
| `ENABLE_NOTIFICATIONS` |   | Réactive les notifications dans toute la supervision (`enable_notifications`). |

## Checks actifs, passifs et fraîcheur

| Commande | Arguments | Effet |
|---|---|---|
| `DISABLE_HOST_SVC_CHECKS` | `<hôte>` | Désactive les checks actifs des services de l'hôte, sans toucher à l'hôte. |
| `ENABLE_HOST_SVC_CHECKS` | `<hôte>` | Réactive les checks actifs des services de l'hôte, sans toucher à l'hôte. |
| `DISABLE_HOSTGROUP_HOST_CHECKS` | `<groupe d'hôtes>` | Désactive les checks actifs des hôtes du groupe. |
| `ENABLE_HOSTGROUP_HOST_CHECKS` | `<groupe d'hôtes>` | Réactive les checks actifs des hôtes du groupe. |
| `DISABLE_HOSTGROUP_PASSIVE_HOST_CHECKS` | `<groupe d'hôtes>` | Désactive les résultats passifs des hôtes du groupe. |
| `ENABLE_HOSTGROUP_PASSIVE_HOST_CHECKS` | `<groupe d'hôtes>` | Réactive les résultats passifs des hôtes du groupe. |
| `DISABLE_HOSTGROUP_SVC_CHECKS` | `<groupe d'hôtes>` | Désactive les checks actifs des services des hôtes du groupe. |
| `ENABLE_HOSTGROUP_SVC_CHECKS` | `<groupe d'hôtes>` | Réactive les checks actifs des services des hôtes du groupe. |
| `DISABLE_HOSTGROUP_PASSIVE_SVC_CHECKS` | `<groupe d'hôtes>` | Désactive les résultats passifs des services des hôtes du groupe. |
| `ENABLE_HOSTGROUP_PASSIVE_SVC_CHECKS` | `<groupe d'hôtes>` | Réactive les résultats passifs des services des hôtes du groupe. |
| `DISABLE_SERVICEGROUP_HOST_CHECKS` | `<groupe de services>` | Désactive les checks actifs des hôtes qui ont un service dans le groupe. |
| `ENABLE_SERVICEGROUP_HOST_CHECKS` | `<groupe de services>` | Réactive les checks actifs des hôtes qui ont un service dans le groupe. |
| `DISABLE_SERVICEGROUP_PASSIVE_HOST_CHECKS` | `<groupe de services>` | Désactive les résultats passifs des hôtes qui ont un service dans le groupe. |
| `ENABLE_SERVICEGROUP_PASSIVE_HOST_CHECKS` | `<groupe de services>` | Réactive les résultats passifs des hôtes qui ont un service dans le groupe. |
| `DISABLE_SERVICEGROUP_SVC_CHECKS` | `<groupe de services>` | Désactive les checks actifs des services du groupe. |
| `ENABLE_SERVICEGROUP_SVC_CHECKS` | `<groupe de services>` | Réactive les checks actifs des services du groupe. |
| `DISABLE_SERVICEGROUP_PASSIVE_SVC_CHECKS` | `<groupe de services>` | Désactive les résultats passifs des services du groupe. |
| `ENABLE_SERVICEGROUP_PASSIVE_SVC_CHECKS` | `<groupe de services>` | Réactive les résultats passifs des services du groupe. |
| `DISABLE_HOST_CHECK` | `<hôte>` | Désactive les checks actifs de l'hôte. |
| `ENABLE_HOST_CHECK` | `<hôte>` | Réactive les checks actifs de l'hôte. |
| `DISABLE_PASSIVE_HOST_CHECKS` | `<hôte>` | Désactive les résultats passifs de l'hôte. |
| `ENABLE_PASSIVE_HOST_CHECKS` | `<hôte>` | Réactive les résultats passifs de l'hôte. |
| `DISABLE_SVC_CHECK` | `<hôte>;<service>` | Désactive les checks actifs du service. |
| `ENABLE_SVC_CHECK` | `<hôte>;<service>` | Réactive les checks actifs du service. |
| `DISABLE_PASSIVE_SVC_CHECKS` | `<hôte>;<service>` | Désactive les résultats passifs du service. |
| `ENABLE_PASSIVE_SVC_CHECKS` | `<hôte>;<service>` | Réactive les résultats passifs du service. |
| `DISABLE_HOST_FRESHNESS_CHECKS` |   | Désactive le contrôle de fraîcheur des hôtes dans toute la supervision (`check_host_freshness`). |
| `ENABLE_HOST_FRESHNESS_CHECKS` |   | Réactive le contrôle de fraîcheur des hôtes dans toute la supervision (`check_host_freshness`). |
| `DISABLE_SERVICE_FRESHNESS_CHECKS` |   | Désactive le contrôle de fraîcheur des services dans toute la supervision (`check_service_freshness`). |
| `ENABLE_SERVICE_FRESHNESS_CHECKS` |   | Réactive le contrôle de fraîcheur des services dans toute la supervision (`check_service_freshness`). |
| `STOP_EXECUTING_HOST_CHECKS` |   | Désactive les checks actifs d'hôtes dans toute la supervision (`execute_host_checks`). |
| `START_EXECUTING_HOST_CHECKS` |   | Réactive les checks actifs d'hôtes dans toute la supervision (`execute_host_checks`). |
| `STOP_ACCEPTING_PASSIVE_HOST_CHECKS` |   | Désactive les résultats passifs d'hôtes dans toute la supervision (`accept_passive_host_checks`). |
| `START_ACCEPTING_PASSIVE_HOST_CHECKS` |   | Réactive les résultats passifs d'hôtes dans toute la supervision (`accept_passive_host_checks`). |
| `STOP_EXECUTING_SVC_CHECKS` |   | Désactive les checks actifs de services dans toute la supervision (`execute_service_checks`). |
| `START_EXECUTING_SVC_CHECKS` |   | Réactive les checks actifs de services dans toute la supervision (`execute_service_checks`). |
| `STOP_ACCEPTING_PASSIVE_SVC_CHECKS` |   | Désactive les résultats passifs de services dans toute la supervision (`accept_passive_service_checks`). |
| `START_ACCEPTING_PASSIVE_SVC_CHECKS` |   | Réactive les résultats passifs de services dans toute la supervision (`accept_passive_service_checks`). |

## Event handlers, flapping, données de performance et OCHP/OCSP

| Commande | Arguments | Effet |
|---|---|---|
| `LAUNCH_HOST_EVENT_HANDLER` | `<hôte>` | Lance l'event handler de l'hôte, même désactivé. |
| `LAUNCH_SVC_EVENT_HANDLER` | `<hôte>;<service>` | Lance l'event handler du service, même désactivé. |
| `DISABLE_SERVICE_FLAP_DETECTION` | `<hôte>;<service>` | Comme `DISABLE_SVC_FLAP_DETECTION`. |
| `DISABLE_HOST_EVENT_HANDLER` | `<hôte>` | Désactive l'event handler de l'hôte. |
| `ENABLE_HOST_EVENT_HANDLER` | `<hôte>` | Réactive l'event handler de l'hôte. |
| `DISABLE_HOST_FLAP_DETECTION` | `<hôte>` | Désactive la détection du flapping de l'hôte. |
| `ENABLE_HOST_FLAP_DETECTION` | `<hôte>` | Réactive la détection du flapping de l'hôte. |
| `STOP_OBSESSING_OVER_HOST` | `<hôte>` | Désactive `ochp_command` pour cet objet. |
| `START_OBSESSING_OVER_HOST` | `<hôte>` | Réactive `ochp_command` pour cet objet. |
| `DISABLE_SVC_EVENT_HANDLER` | `<hôte>;<service>` | Désactive l'event handler du service. |
| `ENABLE_SVC_EVENT_HANDLER` | `<hôte>;<service>` | Réactive l'event handler du service. |
| `DISABLE_SVC_FLAP_DETECTION` | `<hôte>;<service>` | Désactive la détection du flapping du service. |
| `ENABLE_SVC_FLAP_DETECTION` | `<hôte>;<service>` | Réactive la détection du flapping du service. |
| `STOP_OBSESSING_OVER_SVC` | `<hôte>;<service>` | Désactive `ocsp_command` pour cet objet. |
| `START_OBSESSING_OVER_SVC` | `<hôte>;<service>` | Réactive `ocsp_command` pour cet objet. |
| `DISABLE_EVENT_HANDLERS` |   | Désactive les event handlers dans toute la supervision (`enable_event_handlers`). |
| `ENABLE_EVENT_HANDLERS` |   | Réactive les event handlers dans toute la supervision (`enable_event_handlers`). |
| `DISABLE_FLAP_DETECTION` |   | Désactive la détection du flapping dans toute la supervision (`enable_flap_detection`). |
| `ENABLE_FLAP_DETECTION` |   | Réactive la détection du flapping dans toute la supervision (`enable_flap_detection`). |
| `DISABLE_PERFORMANCE_DATA` |   | Désactive les données de performance dans toute la supervision (`process_performance_data`). |
| `ENABLE_PERFORMANCE_DATA` |   | Réactive les données de performance dans toute la supervision (`process_performance_data`). |
| `STOP_OBSESSING_OVER_HOST_CHECKS` |   | Désactive `ochp_command` dans toute la supervision (`obsess_over_hosts`). |
| `START_OBSESSING_OVER_HOST_CHECKS` |   | Réactive `ochp_command` dans toute la supervision (`obsess_over_hosts`). |
| `STOP_OBSESSING_OVER_SVC_CHECKS` |   | Désactive `ocsp_command` dans toute la supervision (`obsess_over_services`). |
| `START_OBSESSING_OVER_SVC_CHECKS` |   | Réactive `ocsp_command` dans toute la supervision (`obsess_over_services`). |

## Changer un réglage

Le changement dure jusqu'au prochain rechargement de la configuration, et au-delà si un module de rétention le garde (voir [rétention](../25-retention.md)). Il n'est jamais écrit dans les fichiers de configuration.

| Commande | Arguments | Effet |
|---|---|---|
| `CHANGE_HOST_CHECK_COMMAND` | `<hôte>;<commande>` | Change `check_command` de l'hôte. |
| `CHANGE_SVC_CHECK_COMMAND` | `<hôte>;<service>;<commande>` | Change `check_command` du service. |
| `CHANGE_HOST_EVENT_HANDLER` | `<hôte>;<commande>` | Change `event_handler` de l'hôte. |
| `CHANGE_SVC_EVENT_HANDLER` | `<hôte>;<service>;<commande>` | Change `event_handler` du service. |
| `CHANGE_GLOBAL_HOST_EVENT_HANDLER` | `<commande>` | Change `global_host_event_handler`. |
| `CHANGE_GLOBAL_SVC_EVENT_HANDLER` | `<commande>` | Change `global_service_event_handler`. |
| `CHANGE_HOST_CHECK_TIMEPERIOD` | `<hôte>;<période>` | Change `check_period` de l'hôte. |
| `CHANGE_SVC_CHECK_TIMEPERIOD` | `<hôte>;<service>;<période>` | Change `check_period` du service. |
| `CHANGE_HOST_NOTIFICATION_TIMEPERIOD` | `<hôte>;<période>` | Change `notification_period` de l'hôte. Un problème qui attendait l'ancienne période suit la nouvelle. |
| `CHANGE_SVC_NOTIFICATION_TIMEPERIOD` | `<hôte>;<service>;<période>` | Change `notification_period` du service. Un problème qui attendait l'ancienne période suit la nouvelle. |
| `CHANGE_CONTACT_HOST_NOTIFICATION_TIMEPERIOD` | `<contact>;<période>` | Change `host_notification_period` du contact. |
| `CHANGE_CONTACT_SVC_NOTIFICATION_TIMEPERIOD` | `<contact>;<période>` | Change `service_notification_period` du contact. |
| `CHANGE_NORMAL_HOST_CHECK_INTERVAL` | `<hôte>;<minutes>` | Change `check_interval` de l'hôte. |
| `CHANGE_NORMAL_SVC_CHECK_INTERVAL` | `<hôte>;<service>;<minutes>` | Change `check_interval` du service. |
| `CHANGE_RETRY_HOST_CHECK_INTERVAL` | `<hôte>;<minutes>` | Change `retry_interval` de l'hôte. |
| `CHANGE_RETRY_SVC_CHECK_INTERVAL` | `<hôte>;<service>;<minutes>` | Change `retry_interval` du service. |
| `CHANGE_MAX_HOST_CHECK_ATTEMPTS` | `<hôte>;<nombre>` | Change `max_check_attempts` de l'hôte. 1 au minimum. |
| `CHANGE_MAX_SVC_CHECK_ATTEMPTS` | `<hôte>;<service>;<nombre>` | Change `max_check_attempts` du service. 1 au minimum. |
| `CHANGE_CUSTOM_HOST_VAR` | `<hôte>;<macro>;<valeur>` | Change une macro personnalisée de l'hôte. |
| `CHANGE_CUSTOM_SVC_VAR` | `<hôte>;<service>;<macro>;<valeur>` | Change une macro personnalisée du service. |
| `CHANGE_CUSTOM_CONTACT_VAR` | `<contact>;<macro>;<valeur>` | Change une macro personnalisée du contact. |
| `CHANGE_SVC_MODATTR` | `<hôte>;<service>;<valeur>` | Change `modified_attributes`. `0` annule tout ce que les commandes externes ont changé : le service retrouve sa configuration. Plus finement, un bit remis à 0 rend au réglage sa valeur de la configuration, un bit mis à 1 inverse le réglage : `1` notifications, `2` checks actifs, `4` résultats passifs, `8` event handler, `16` flapping, `64` données de performance, `128` `obsess_over_service`, `8192` fraîcheur. |
| `CHANGE_HOST_MODATTR` | `<hôte>;<valeur>` | De même pour l'hôte (`128` : `obsess_over_host`). |
| `CHANGE_CONTACT_MODATTR` | `<contact>;<valeur>` | Change seulement la valeur enregistrée. Aucun réglage du contact ne change. |
| `CHANGE_CONTACT_MODHATTR` | `<contact>;<valeur>` | Change seulement la valeur enregistrée. Aucun réglage du contact ne change. |
| `CHANGE_CONTACT_MODSATTR` | `<contact>;<valeur>` | Change seulement la valeur enregistrée. Aucun réglage du contact ne change. |
| `ADD_SIMPLE_HOST_DEPENDENCY` | `<hôte dépendant>;<hôte maître>` | Fait dépendre un hôte d'un autre, jusqu'au prochain rechargement de la configuration. |
| `DEL_HOST_DEPENDENCY` | `<hôte dépendant>;<hôte maître>` | Retire la dépendance d'un hôte envers un autre, jusqu'au prochain rechargement de la configuration. |

## Shinken lui-même

| Commande | Arguments | Effet |
|---|---|---|
| `RESTART_PROGRAM` |   | Lance la commande nommée `restart-shinken`. L'arbiter écrit une erreur si elle n'existe pas. |
| `RESTART_PROCESS` |   | Comme `RESTART_PROGRAM`. C'est le nom qu'envoie Thruk. |
| `RELOAD_CONFIG` |   | Lance la commande nommée `reload-shinken`. L'arbiter écrit une erreur si elle n'existe pas. |
| `SAVE_STATE_INFORMATION` |   | Sauvegarde l'état tout de suite, par le module de rétention. |
| `ADD_SIMPLE_POLLER` | `<realm>;<nom>;<adresse>;<port>` | Ajoute un poller au realm. Refusée sans `allow_add_simple_poller=1` dans [shinken.cfg](directives-shinken-cfg.md). |

## Commandes Nagios non prises en charge

Shinken les reconnaît, écrit « is not supported by Shinken, it does nothing » et ne fait rien : `DISABLE_FAILURE_PREDICTION`, `ENABLE_FAILURE_PREDICTION`, `PROCESS_FILE`, `READ_STATE_INFORMATION`, `SHUTDOWN_PROGRAM`.

Toute autre commande de Nagios est inconnue de Shinken.

Retour à l'[index de la référence](README.md).
