<!-- Page générée par doc/tools/gen_reference.py : ne pas la modifier à la main. Les textes sont dans doc/tools/reference_texts.py. -->

# Directives de shinken.cfg

Paramètres globaux, lus par l'arbiter. Il en transmet une partie aux autres daemons. Ils s'écrivent `directive=valeur`, hors d'un bloc `define`, dans `shinken.cfg` ou dans un fichier qu'il charge. La colonne « Défaut » dit ce que vaut une directive absente ; vide = rien. Elle peut différer de la valeur écrite dans le `shinken.cfg` livré.

Un paramètre inconnu donne l'avertissement « Guessing the property … type ». Une valeur invalide fait refuser la configuration.

## Fichiers à charger

Ces directives ne sont suivies que dans le fichier donné à l'arbiter (`-c`), pas dans les fichiers qu'il charge. Un chemin relatif part du dossier de ce fichier. Un fichier ou un dossier absent ou illisible fait refuser la configuration.

| Directive | Type | Effet |
|---|---|---|
| `cfg_dir` | chemin | Dossier dont tous les fichiers `.cfg` sont chargés, sous-dossiers compris, dans l'ordre alphabétique. Répétable : les dossiers sont lus dans l'ordre des lignes. Un sous-dossier illisible est ignoré, avec un avertissement. |
| `cfg_file` | chemin | Fichier chargé. Répétable. |
| `resource_file` | chemin | Comme `cfg_file`. Les macros `$NOM$` peuvent aussi être dans un dossier chargé par `cfg_dir`, comme `resource.d`. |
| `triggers_dir` | chemin | Dossier de fichiers `.trig`, sous-dossiers compris : voir `trigger_name` d'un [hôte](objet-host.md). Répétable. L'arbiter écrit l'avertissement « Guessing the property triggers_dir type », sans conséquence. |

Une ligne `$NOM$=valeur` crée la macro `$NOM$`, utilisable dans toutes les commandes : voir [macros](macros.md). Les plus connues sont `$USER1$` à `$USER256$`.

## Directives prises en compte

| Directive | Type | Défaut | Effet |
|---|---|---|---|
| `accept_passive_host_checks` | 0 ou 1 | `1` | 0 = refuser tous les résultats passifs d'hôtes. |
| `accept_passive_service_checks` | 0 ou 1 | `1` | 0 = refuser tous les résultats passifs de services. |
| `additional_freshness_latency` | entier | `15` | Secondes ajoutées à `freshness_threshold`. |
| `aggressive_memory_management` | 0 ou 1 | `0` | 1 = rendre régulièrement la mémoire libre au système (`malloc_trim` de la glibc). |
| `allow_add_simple_poller` | 0 ou 1 | `0` | 1 = accepter la commande externe `ADD_SIMPLE_POLLER`, qui ajoute un poller. Il reçoit les checks de son realm, mots de passe compris. |
| `ca_cert` | texte | `/etc/shinken/certs/ca.pem` | Autorité qui a signé les certificats des daemons. Vide = les certificats ne sont pas vérifiés. Donner un chemin complet. |
| `cached_host_check_horizon` | entier | `0` | Âge maximal, en secondes, du résultat d'un hôte maître pour qu'une dépendance s'en serve sans relancer son check. |
| `cached_service_check_horizon` | entier | `0` | Âge maximal, en secondes, du résultat d'un service maître pour qu'une dépendance s'en serve sans relancer son check. |
| `check_external_commands` | 0 ou 1 | `1` | 0 = refuser toutes les commandes externes : Livestatus (donc Thruk), tube, receiver. Les résultats passifs en font partie. |
| `check_for_orphaned_hosts` | 0 ou 1 | `1` | 0 = ne pas relancer les checks d'hôtes dont le résultat ne revient pas : voir `time_to_orphanage`. |
| `check_for_orphaned_services` | 0 ou 1 | `1` | 0 = ne pas relancer les checks de services dont le résultat ne revient pas : voir `time_to_orphanage`. |
| `check_host_freshness` | 0 ou 1 | `1` | 0 = pas de contrôle de fraîcheur des hôtes. |
| `check_service_freshness` | 0 ou 1 | `1` | 0 = pas de contrôle de fraîcheur des services. |
| `cleaning_queues_interval` | entier | `900` | Secondes entre deux nettoyages des files du scheduler, quand un satellite ne vient plus les vider. 0 = jamais. |
| `command_file` | texte |   | Tube nommé des commandes externes. Si l'arbiter ne charge aucun module `named_pipe`, il en ajoute un avec ce chemin, et deux avertissements. |
| `conflict_policy` | texte | `loose` | Deux objets du même nom et du même `definition_order` : `loose` garde le dernier lu, avec un avertissement ; `strict` refuse la configuration. |
| `daemon_enabled` | 0 ou 1 | `1` | 0 = l'arbiter s'arrête aussitôt. |
| `daemon_thread_pool_size` | entier | `16` | Nombre de requêtes HTTP que l'arbiter sert en même temps. |
| `disable_old_nagios_parameters_whining` | 0 ou 1 | `0` | 1 = ne plus avertir des paramètres Nagios abandonnés. |
| `enable_environment_macros` | 0 ou 1 | `1` | 1 = donner aussi les macros aux commandes dans leurs variables d'environnement (`NAGIOS_*`). Coûteux. |
| `enable_event_handlers` | 0 ou 1 | `1` | 0 = aucun event handler. |
| `enable_flap_detection` | 0 ou 1 | `1` | 0 = aucune détection du flapping. |
| `enable_notifications` | 0 ou 1 | `1` | 0 = aucune notification. |
| `enable_problem_impacts_states_change` | 0 ou 1 | `0` | 1 = ce qui dépend d'un élément en panne passe en UNREACHABLE (hôte) ou UNKNOWN (service). |
| `enable_problem_impacts_states_reprocessing` | 0 ou 1 | `0` | 1 = recalculer les problèmes et leurs impacts au chargement de la rétention. Ne vaut qu'avec `enable_problem_impacts_states_change=1`. |
| `event_handler_timeout` | entier | `30` | Durée maximale, en secondes, d'un event handler. |
| `execute_host_checks` | 0 ou 1 | `1` | 0 = aucun check actif d'hôte. |
| `execute_service_checks` | 0 ou 1 | `1` | 0 = aucun check actif de service. |
| `flap_history` | entier | `20` | Nombre de résultats regardés pour détecter le flapping. |
| `global_host_event_handler` | texte |   | Event handler des hôtes qui n'ont pas le leur. |
| `global_service_event_handler` | texte |   | Event handler des services qui n'ont pas le leur. |
| `high_host_flap_threshold` | entier | `30` | Pourcentage au-dessus duquel le flapping d'un hôte commence, quand son `high_flap_threshold` vaut -1. Un hôte a par défaut son propre seuil, 50. |
| `high_service_flap_threshold` | entier | `30` | Pourcentage au-dessus duquel le flapping d'un service commence, quand le service n'a pas de seuil. |
| `host_check_timeout` | entier | `30` | Durée maximale, en secondes, d'un check d'hôte. |
| `host_perfdata_command` | texte |   | Commande lancée par un reactionner après chaque check d'hôte qui a des données de performance. |
| `http_allow_unauthenticated` | 0 ou 1 | `0` | 1 = l'arbiter répond aussi aux requêtes sans secret. Seulement le temps d'une migration. |
| `human_timestamp_log` | 0 ou 1 | `0` | 1 = dates lisibles dans les journaux de l'arbiter et des schedulers. Les autres daemons gardent un horodatage Unix. |
| `idontcareaboutsecurity` | 0 ou 1 | `0` | 1 = accepter de tourner sous le compte `root`. Refusé sinon. |
| `illegal_macro_output_chars` | texte | `` `~\$&\|'"<>; `` | Caractères retirés de ce qu'écrivent les plugins et les utilisateurs, avant de le mettre dans une commande. Ils permettraient de lancer un programme. Vide = pas de filtre, avec un avertissement. Le `;` s'écrit `\;`. |
| `illegal_object_name_chars` | texte | `` `~!$%^&*"\|'<>?,()= `` | Caractères refusés dans les noms d'objets. |
| `interval_length` | entier | `60` | Durée, en secondes, d'une « minute » dans `check_interval`, `retry_interval`, `notification_interval`, etc. |
| `local_log` | texte | `/var/log/shinken/arbiterd.log` | Fichier journal de l'arbiter. |
| `lock_file` | texte | `/var/run/shinken/arbiterd.pid` | Fichier qui contient le numéro du processus arbiter. |
| `log_backup_count` | entier | `5` | Nombre d'anciens journaux gardés, un par jour. 0 = tous. |
| `log_event_handlers` | 0 ou 1 | `1` | 0 = ne pas écrire les event handlers dans le journal. |
| `log_external_commands` | 0 ou 1 | `1` | 0 = ne pas écrire les commandes externes dans le journal. |
| `log_initial_states` | 0 ou 1 | `1` | 1 = écrire l'état de chaque objet au démarrage. |
| `log_level` | niveau | `WARNING` | Messages écrits par l'arbiter sur sa sortie : `DEBUG`, `INFO`, `WARNING`, `ERROR` ou `CRITICAL`. Son fichier journal garde toujours INFO et plus : voir [journaux](../../exploitation/08-logs.md). |
| `log_notifications` | 0 ou 1 | `1` | 0 = ne pas écrire les notifications dans le journal. |
| `log_passive_checks` | 0 ou 1 | `1` | 0 = ne pas écrire les résultats passifs dans le journal. |
| `low_host_flap_threshold` | entier | `20` | Pourcentage sous lequel le flapping d'un hôte cesse, quand son `low_flap_threshold` vaut -1. Un hôte a par défaut son propre seuil, 25. |
| `low_service_flap_threshold` | entier | `20` | Pourcentage sous lequel le flapping d'un service cesse, quand le service n'a pas de seuil. |
| `max_host_check_spread` | entier | `30` | Minutes sur lesquelles sont étalés les premiers checks des nouveaux hôtes, et les checks en retard après un arrêt. |
| `max_plugins_output_length` | entier | `8192` | Taille maximale, en caractères, de la sortie gardée d'un plugin. |
| `max_service_check_spread` | entier | `30` | Minutes sur lesquelles sont étalés les premiers checks des nouveaux services, et les checks en retard après un arrêt. |
| `modules_dir` | texte | `/var/lib/shinken/modules` | Dossier des modules, sur la machine de l'arbiter. |
| `no_event_handlers_during_downtimes` | 0 ou 1 | `0` | 1 = pas d'event handler pendant un downtime. |
| `notification_timeout` | entier | `30` | Durée maximale, en secondes, d'une commande de notification. |
| `obsess_over_hosts` | 0 ou 1 | `0` | 1 = lancer `ochp_command` après chaque check d'un hôte qui a `obsess_over_host 1`. |
| `obsess_over_services` | 0 ou 1 | `0` | 1 = lancer `ocsp_command` après chaque check d'un service qui a `obsess_over_service 1`. |
| `ochp_command` | texte |   | Commande lancée par un reactionner après chaque check d'hôte. |
| `ochp_timeout` | entier | `15` | Durée maximale, en secondes, de `ochp_command`. |
| `ocsp_command` | texte |   | Commande lancée par un reactionner après chaque check de service. |
| `ocsp_timeout` | entier | `15` | Durée maximale, en secondes, de `ocsp_command`. |
| `perfdata_timeout` | entier | `5` | Durée maximale, en secondes, de `host_perfdata_command` et de `service_perfdata_command`. |
| `prefix` | texte | `/usr/local/shinken/` | Valeur de la macro `$PREFIX$`. Rien d'autre. |
| `process_performance_data` | 0 ou 1 | `1` | 0 = ne garder, ni transmettre, aucune donnée de performance. |
| `retention_update_interval` | entier | `60` | Minutes entre deux sauvegardes de l'état par le module de rétention. 0 = seulement à l'arrêt. |
| `runners_timeout` | entier | `3600` | Durée maximale, en secondes, d'un script de découverte (`shinken-discovery`). |
| `server_cert` | texte | `/etc/shinken/certs/server.cert` | Certificat de l'arbiter. Donner un chemin complet. |
| `server_key` | texte | `/etc/shinken/certs/server.key` | Clé privée du certificat de l'arbiter. Donner un chemin complet. |
| `service_check_timeout` | entier | `60` | Durée maximale, en secondes, d'un check de service. |
| `service_perfdata_command` | texte |   | Commande lancée par un reactionner après chaque check de service qui a des données de performance. |
| `shared_secret_file` | texte |   | Fichier du secret partagé, pour l'arbiter. Vide = variable `SHINKEN_SHARED_SECRET_FILE`, puis `/etc/shinken/shared_secret`, puis `/var/lib/shinken/shared_secret`. |
| `shinken_group` | texte | groupe courant | Groupe de l'arbiter. |
| `shinken_user` | texte | compte courant | Compte de l'arbiter. |
| `statsd_enabled` | 0 ou 1 | `0` | 1 = envoyer les statistiques de fonctionnement à un serveur StatsD. |
| `statsd_host` | texte | `localhost` | Serveur StatsD, joint en IPv4. |
| `statsd_interval` | entier | `5` | Secondes entre deux envois. 1 au minimum. |
| `statsd_pattern` | texte |   | Modèle du nom des métriques, avec `{name}` (nom du daemon), `{service}` (type du daemon) et `{metric}`. |
| `statsd_port` | entier | `8125` | Port UDP du serveur StatsD. |
| `statsd_prefix` | texte | `shinken` | Début du nom des métriques. Ignoré si `statsd_pattern` est rempli. |
| `statsd_types` | texte | toutes | Familles envoyées, séparées par des virgules : `system`, `object`, `queue`, `perf`. Vide = toutes. |
| `strip_idname_fqdn` | 0 ou 1 | `1` | 1 = `shinken-discovery` retire le domaine du nom des machines découvertes. |
| `timeout_exit_status` | entier | `2` | Code retour d'un check arrêté parce qu'il est trop long. 2 = CRITICAL. |
| `use_aggressive_host_checking` | 0 ou 1 | `0` | 0 = le code retour 1 d'un check d'hôte veut dire UP. 1 = il veut dire DOWN. |
| `use_local_log` | 0 ou 1 | `1` | 0 = l'arbiter n'écrit pas de fichier journal. |
| `use_regexp_matching` | 0 ou 1 | `0` | 1 = la configuration est refusée : cette fonction de Nagios n'existe pas dans Shinken. |
| `use_retained_program_state` | 0 ou 1 | `1` | 1 = la rétention garde les réglages globaux changés par une commande externe (`DISABLE_NOTIFICATIONS`…). 0 = la configuration revient à chaque redémarrage ou rechargement. |
| `use_ssl` | 0 ou 1 | `0` | 1 = l'arbiter écoute en HTTPS. Vaut aussi pour les daemons déclarés sans `use_ssl`. Voir [sécurité](../../exploitation/09-securite.md). |
| `use_timezone` | texte |   | Fuseau horaire (`Europe/Paris`) de l'arbiter, et des autres daemons qui n'ont pas le leur. En conteneur, préférer la variable `TZ`. |
| `workdir` | texte | `/var/run/shinken/` | Dossier de travail de l'arbiter. Créé s'il n'existe pas. |

## Directives sans effet

Shinken les accepte, mais rien ne les lit. `shinken-arbiter -v` les nomme sous l'avertissement « The following parameter(s) are not currently managed ».

| Directive | Remarque |
|---|---|
| `auto_reschedule_checks` |   |
| `auto_rescheduling_interval` |   |
| `auto_rescheduling_window` |   |
| `broker_module` | Déclarer un objet [module](objet-module.md) et le nommer dans le broker. |
| `date_format` | Les macros de date ont un format fixe : voir [macros](macros.md). |
| `enable_embedded_perl` |   |
| `enable_predictive_host_dependency_checks` | Voir `cached_host_check_horizon`. |
| `enable_predictive_service_dependency_checks` | Voir `cached_service_check_horizon`. |
| `graceful_enabled` | Se règle dans [daemons/*.ini](options-daemons-ini.md) ; l'arbiter n'a pas cette fonction. |
| `hard_ssl_name_check` | Se règle dans la déclaration de chaque daemon ([scheduler](objet-scheduler.md), etc.). |
| `host_freshness_check_interval` | La fraîcheur est contrôlée toutes les 10 secondes. |
| `host_perfdata_file_processing_command` |   |
| `host_perfdata_file_processing_interval` |   |
| `http_backend` | Le serveur HTTP est toujours Cheroot. |
| `log_host_retries` | Les tentatives non confirmées (SOFT) sont toujours journalisées. |
| `log_rotation_method` | Un journal par jour : voir `log_backup_count`. |
| `log_service_retries` | Les tentatives non confirmées (SOFT) sont toujours journalisées. |
| `pack_distribution_file` | La répartition des hôtes entre schedulers n'est pas mémorisée. Après un ajout d'hôtes, un hôte peut changer de scheduler. Il perd son état si les schedulers n'ont pas le même fichier de rétention. |
| `passive_host_checks_are_soft` |   |
| `service_freshness_check_interval` | La fraîcheur est contrôlée toutes les 10 secondes. |
| `service_perfdata_file_processing_command` |   |
| `service_perfdata_file_processing_interval` |   |
| `soft_state_dependencies` | Une dépendance regarde l'état courant du maître. |
| `translate_passive_host_checks` |   |
| `use_embedded_perl_implicitly` |   |
| `use_true_regexp_matching` |   |
| `webui_host` | Se règle dans le module [status-webui](parametres-modules.md). |
| `webui_lock_file` |   |
| `webui_port` | Se règle dans le module [status-webui](parametres-modules.md). |

## Directives qui demandent un module absent

Chacune ajoute aux brokers, ou aux schedulers pour `state_retention_file`, un module que cette version ne contient pas. L'arbiter écrit « The module … is autogenerated », puis le daemon « The module type … was not found in modules! ». À retirer, sauf si vous avez installé ce module dans `modules_dir`.

| Directive | Type du module |
|---|---|
| `host_perfdata_file` | `host_perfdata` |
| `host_perfdata_file_mode` | `host_perfdata` |
| `host_perfdata_file_template` | `host_perfdata` |
| `state_retention_file` | `nagios_retention_file` |
| `service_perfdata_file` | `service_perfdata` |
| `service_perfdata_file_mode` | `service_perfdata` |
| `service_perfdata_file_template` | `service_perfdata` |
| `log_archive_path` | `simple_log` |
| `log_file` | `simple_log` |
| `object_cache_file` | `status_dat` |
| `status_file` | `status_dat` |
| `status_update_interval` | `status_dat` |
| `use_syslog` | `syslog` |

## Paramètres Nagios abandonnés

Shinken les ignore et écrit « The parameter … is useless and can be removed from the configuration », sauf avec `disable_old_nagios_parameters_whining=1`.

`admin_email`, `admin_pager`, `api_key`, `bare_update_checks`, `check_for_updates`, `check_result_path`, `check_result_reaper_frequency`, `child_processes_fork_twice`, `command_check_interval`, `debug_file`, `debug_level`, `debug_verbosity`, `event_broker_options`, `external_command_buffer_slots`, `free_child_process_memory`, `host_inter_check_delay_method`, `http_proxy`, `max_check_result_file_age`, `max_check_result_reaper_time`, `max_concurrent_checks`, `max_debug_file_size`, `precached_object_file`, `retain_state_information`, `retained_contact_host_attribute_mask`, `retained_contact_service_attribute_mask`, `retained_host_attribute_mask`, `retained_process_host_attribute_mask`, `retained_process_service_attribute_mask`, `retained_service_attribute_mask`, `secret`, `service_inter_check_delay_method`, `service_interleave_factor`, `sleep_time`, `temp_file`, `use_large_installation_tweaks`, `use_multiprocesses_serializer`, `use_retained_scheduling_info`.

Retour à l'[index de la référence](README.md).
