<!-- Page générée par doc/tools/gen_reference.py : ne pas la modifier à la main. Les textes sont dans doc/tools/reference_texts.py. -->

# Service (service)

Directives d'un bloc `define service { ... }`. La colonne « Défaut » dit ce que vaut une directive absente ; vide = rien. « Obligatoire » : sans elle, la configuration est refusée. Elle peut venir d'un modèle (`use`).

Un service s'attache à des hôtes par `host_name`, à des groupes d'hôtes par `hostgroup_name`, ou aux hôtes d'un modèle : voir [concepts](../02-concepts.md).

Les durées en minutes sont comptées en unités de `interval_length` secondes ([shinken.cfg](directives-shinken-cfg.md)) : 60 par défaut.

Une directive qui commence par `_` est une macro personnalisée : voir [macros](macros.md).

| Directive | Type | Défaut | Effet |
|---|---|---|---|
| `action_url` | texte |   | Adresse d'une page d'action, affichée dans les interfaces. |
| `active_checks_enabled` | 0 ou 1 | `1` | 1 = Shinken lance lui-même les checks. |
| `business_impact` | entier | `2` | Importance métier, de 0 (faible) à 5 (critique). Voir `min_business_impact` des contacts. |
| `business_impact_modulations` | liste |   | Objets [businessimpactmodulation](objet-businessimpactmodulation.md) : autre importance métier selon la période. |
| `business_rule_downtime_as_ack` | 0 ou 1 | `0` | 1 = un élément en downtime compte comme acquitté pour `business_rule_smart_notifications`. |
| `business_rule_host_notification_options` | liste |   | Remplace `notification_options` des hôtes membres de la règle métier. |
| `business_rule_output_template` | texte |   | Modèle de la sortie d'une règle métier. Voir [règles métier](../21-business-rules.md). |
| `business_rule_service_notification_options` | liste |   | Remplace `notification_options` des services membres de la règle métier. |
| `business_rule_smart_notifications` | 0 ou 1 | `0` | 1 = pas de notification de la règle métier quand tous ses problèmes sont acquittés. |
| `check_command` | texte | **obligatoire** | Commande de check, puis ses arguments séparés par `!` (`check_tcp!443`). |
| `check_freshness` | 0 ou 1 | `0` | 1 = lancer `check_command` quand les résultats passifs n'arrivent plus. Ne vaut que si les checks passifs sont acceptés et les checks actifs désactivés. |
| `check_interval` | entier | **obligatoire** | Minutes entre deux checks quand l'état est OK, UP, ou en panne confirmée (HARD). 0 = pas de check périodique. |
| `check_period` | texte | toujours | Période pendant laquelle Shinken lance les checks actifs. |
| `checkmodulations` | liste |   | Objets [checkmodulation](objet-checkmodulation.md) : autre commande de check selon la période. |
| `contact_groups` | liste |   | Groupes de contacts, ajoutés à `contacts`. |
| `contacts` | liste |   | Contacts prévenus. Livestatus ne montre l'objet qu'à eux quand l'interface envoie un nom d'utilisateur. |
| `default_value` | texte |   | Valeur des clés de `duplicate_foreach` qui n'en ont pas. |
| `definition_order` | entier | `100` | Quand deux objets portent le même nom, celui qui a la valeur la plus basse est gardé. À égalité, voir `conflict_policy` dans [shinken.cfg](directives-shinken-cfg.md). |
| `display_name` | texte |   | Nom affiché dans les interfaces à la place du nom de l'objet. |
| `duplicate_foreach` | texte |   | Nom d'une macro d'hôte (`_DISKS`). Le service est créé une fois pour chaque valeur de cette macro. Voir [un service par valeur](../22-duplicate-foreach.md). |
| `escalations` | liste |   | Objets [escalation](objet-escalation.md) appliqués. |
| `event_handler` | texte |   | Commande lancée à chaque échec non confirmé (SOFT), à la confirmation de la panne et au retour à la normale. Voir [event handlers](../14-flapping-et-event-handlers.md). |
| `event_handler_enabled` | 0 ou 1 | `0` | 1 = lancer `event_handler`. |
| `first_notification_delay` | entier | `0` | Minutes d'attente avant la première notification, comptées depuis l'état HARD. |
| `flap_detection_enabled` | 0 ou 1 | `1` | 1 = détecter les changements d'état trop fréquents. |
| `flap_detection_options` | liste | `o,w,c,u` | États comptés comme un changement : `o`, `d`, `u` pour un hôte ; `o`, `w`, `c`, `u` pour un service. |
| `freshness_threshold` | entier | `0` | Âge maximal du dernier résultat, en **secondes**. `additional_freshness_latency` s'y ajoute. 0 = pas de contrôle. |
| `high_flap_threshold` | entier | `-1` | Pourcentage de changements d'état au-dessus duquel le flapping commence. -1 = seuil global de shinken.cfg. |
| `host_dependency_enabled` | 0 ou 1 | `1` | 0 = le service ne dépend plus de son hôte : ses notifications partent même si l'hôte est en panne. |
| `host_name` | texte | **obligatoire**, ou `hostgroup_name`, ou hôtes d'un modèle | Hôtes auxquels le service est attaché, séparés par des virgules. |
| `hostgroup_name` | texte |   | Groupes d'hôtes dont chaque hôte reçoit le service. |
| `icon_image` | texte |   | Image de l'objet, transmise par Livestatus aux interfaces. |
| `icon_image_alt` | texte |   | Texte de remplacement de `icon_image`. |
| `initial_output` | texte |   | Sortie affichée avant le premier check. |
| `initial_state` | caractère | `OK`, en attente | État supposé avant le premier check : `o`, `d`, `u` pour un hôte ; `o`, `w`, `c`, `u` pour un service. |
| `is_volatile` | 0 ou 1 | `0` | 1 = chaque résultat en échec confirmé déclenche une notification et un event handler. |
| `labels` | liste |   | Étiquettes utilisables dans une règle métier (`l:étiquette`). |
| `low_flap_threshold` | entier | `-1` | Pourcentage de changements d'état sous lequel le flapping cesse. -1 = seuil global de shinken.cfg. |
| `macromodulations` | liste |   | Objets [macromodulation](objet-macromodulation.md) : autres macros selon la période. |
| `maintenance_check_command` | texte |   | Commande qui dit si l'objet est en maintenance. Code retour 0 = en production, 2 = en maintenance : un downtime est posé. Un autre code est signalé dans le journal. |
| `maintenance_check_interval` | entier | `0` | Minutes entre deux `maintenance_check_command`. 0 = 5 minutes. Le downtime posé dure 3 fois cet intervalle, sauf s'il est renouvelé. |
| `maintenance_check_period` | texte |   | Période pendant laquelle `maintenance_check_command` est lancée. Vide = toujours. |
| `maintenance_checks_enabled` | 0 ou 1 | `0` | 1 = lancer `maintenance_check_command`. Il faut aussi que les checks actifs de l'objet soient activés. |
| `maintenance_period` | texte |   | Période de maintenance régulière : Shinken pose un downtime pendant chaque plage. |
| `maintenance_retry_interval` | entier | `0` | Minutes entre deux `maintenance_check_command` quand le dernier a dit « en maintenance ». 0 = comme `maintenance_check_interval`. |
| `max_check_attempts` | entier | `1` | Nombre de résultats en échec, à la suite, avant que le problème soit confirmé (HARD). Même avec 1, un objet qui n'a encore jamais eu de résultat passe d'abord par SOFT. |
| `name` | texte |   | Nom du modèle, utilisé par `use` dans les autres objets. |
| `notes` | texte |   | Texte libre, affiché dans les interfaces. |
| `notes_url` | texte |   | Adresse d'une documentation, affichée dans les interfaces. |
| `notification_interval` | entier | `60` | Minutes entre deux rappels. 0 = pas de rappel. |
| `notification_options` | liste | `w,u,c,r,f,s` | Événements notifiés. Hôte : `d` (DOWN), `u` (UNREACHABLE), `r` (retour), `f` (flapping), `s` (downtime), `n` (aucun). Service : `w`, `u`, `c`, `r`, `f`, `s`, `n`. |
| `notification_period` | texte | toujours | Période pendant laquelle les notifications partent. |
| `notifications_enabled` | 0 ou 1 | `1` | 1 = envoyer les notifications. |
| `obsess_over_service` | 0 ou 1 | `0` | 1 = lancer `ocsp_command` après chaque check du service. Il faut aussi `obsess_over_services=1` dans shinken.cfg. |
| `passive_checks_enabled` | 0 ou 1 | `1` | 1 = accepter les résultats envoyés de l'extérieur. |
| `poller_tag` | texte | `None` | Tag des pollers qui exécutent les checks. Il passe avant celui de la commande. |
| `priority` | entier | `100` | Ordre dans lequel les checks en attente sont donnés aux pollers : la valeur la plus basse d'abord. |
| `process_perf_data` | 0 ou 1 | `1` | 0 = les données de performance ne sont ni gardées, ni transmises aux modules. |
| `reactionner_tag` | texte | `None` | Tag des reactionners qui exécutent les event handlers et les notifications. Il passe avant celui de la commande. |
| `register` | 0 ou 1 | `1` | 0 = l'objet n'est qu'un modèle, il n'est pas créé. |
| `resultmodulations` | liste |   | Objets [resultmodulation](objet-resultmodulation.md) : autre code retour selon la période. |
| `retry_interval` | entier | **obligatoire** | Minutes entre deux checks pendant un problème pas encore confirmé (SOFT). 0 = comme `check_interval`. |
| `service_dependencies` | liste |   | Services maîtres de celui-ci, sous la forme `hôte,service,hôte,service`. |
| `service_description` | texte | **obligatoire** | Nom du service, unique pour un hôte. Les caractères de `illegal_object_name_chars` sont refusés. |
| `servicegroups` | liste |   | Groupes auxquels le service appartient. |
| `snapshot_command` | texte |   | Commande lancée pendant un problème, pour garder une trace (liste des processus, par exemple). Son résultat va aux modules du broker ; aucun module livré ne le garde. Voir [snapshots](../14-flapping-et-event-handlers.md#snapshots). |
| `snapshot_criteria` | liste | `w,c,u` | États pendant lesquels `snapshot_command` est lancée. |
| `snapshot_enabled` | 0 ou 1 | `0` | 1 = lancer `snapshot_command`. |
| `snapshot_interval` | entier | `5` | Minutes, au minimum, entre deux `snapshot_command`. |
| `snapshot_period` | texte |   | Période pendant laquelle `snapshot_command` peut être lancée. |
| `stalking_options` | liste |   | États pour lesquels tout changement de la sortie du check est écrit dans `schedulerd.log`. Hôte : `o` pour UP, `d` pour DOWN, `u` pour les seuls checks qui finissent par le code 3. Service : `o`, `w`, `c`, `u`. Voir [changements de texte](../14-flapping-et-event-handlers.md#changements-de-texte-stalking_options). |
| `time_to_orphanage` | entier | `300` | Secondes après lesquelles un check envoyé, dont le résultat n'est pas revenu, est abandonné et relancé. 0 = jamais. Vaut aussi pour les event handlers et les notifications ; avec 0, une notification est quand même renvoyée après 300 secondes. |
| `trigger` | texte |   | Code Python lancé par le scheduler après chaque résultat, avec les droits du daemon. `\n` y marque une fin de ligne. Voir [triggers](../21-business-rules.md#calculer-un-état-en-python-triggers). |
| `trigger_broker_raise_enabled` | 0 ou 1 | `0` | 1 = le résultat n'est publié qu'après le passage du trigger. |
| `trigger_name` | texte |   | Nom d'un fichier `<nom>.trig` d'un dossier `triggers_dir`, lancé par le scheduler après chaque résultat, avec les droits du daemon. Voir [triggers](../21-business-rules.md#calculer-un-état-en-python-triggers). |
| `use` | liste |   | Modèles dont l'objet hérite, séparés par des virgules. Le premier est prioritaire. |

## Directives sans effet

Shinken les accepte, mais rien ne les lit. `shinken-arbiter -v` avertit quand la valeur de `merge_host_contacts`, `parallelize_check`, `retain_nonstatus_information`, `retain_status_information` demande autre chose que ce qui est toujours fait.

| Directive | Remarque |
|---|---|
| `aggregation` |   |
| `custom_views` |   |
| `failure_prediction_enabled` | Affiché par Livestatus, toujours à 0. |
| `icon_set` |   |
| `merge_host_contacts` | Un service sans `contacts` ni `contact_groups` prend ceux de son hôte. |
| `parallelize_check` | Les checks sont toujours lancés en parallèle. |
| `retain_nonstatus_information` | La rétention garde toujours les commentaires et les réglages : voir [rétention](../25-retention.md). |
| `retain_status_information` | La rétention garde toujours l'état : voir [rétention](../25-retention.md). |
| `trending_policies` |   |

Retour à l'[index de la référence](README.md).
