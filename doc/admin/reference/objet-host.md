<!-- Page générée par doc/tools/gen_reference.py : ne pas la modifier à la main. Les textes sont dans doc/tools/reference_texts.py. -->

# Hôte (host)

Directives d'un bloc `define host { ... }`. La colonne « Défaut » dit ce que vaut une directive absente ; vide = rien. « Obligatoire » : sans elle, la configuration est refusée. Elle peut venir d'un modèle (`use`).

Les adresses `address0` à `address31` sont regroupées sur une ligne.

Les durées en minutes sont comptées en unités de `interval_length` secondes ([shinken.cfg](directives-shinken-cfg.md)) : 60 par défaut.

Une directive qui commence par `_` est une macro personnalisée : voir [macros](macros.md).

| Directive | Type | Défaut | Effet |
|---|---|---|---|
| `action_url` | texte |   | Adresse d'une page d'action, affichée dans les interfaces. |
| `active_checks_enabled` | 0 ou 1 | `1` | 1 = Shinken lance lui-même les checks. |
| `address` | texte | valeur de `host_name` | Adresse IP ou nom DNS donné aux checks (`$HOSTADDRESS$`). |
| `address0 … address31` | texte |   | Adresses supplémentaires, pour les checks (`$HOSTADDRESS0$` à `$HOSTADDRESS31$`). |
| `alias` | texte | valeur de `host_name` | Nom long, affiché dans les interfaces. |
| `business_impact` | entier | `2` | Importance métier, de 0 (faible) à 5 (critique). Voir `min_business_impact` des contacts. |
| `business_impact_modulations` | liste |   | Objets [businessimpactmodulation](objet-businessimpactmodulation.md) : autre importance métier selon la période. |
| `business_rule_downtime_as_ack` | 0 ou 1 | `0` | 1 = un élément en downtime compte comme acquitté pour `business_rule_smart_notifications`. |
| `business_rule_host_notification_options` | liste |   | Remplace `notification_options` des hôtes membres de la règle métier. |
| `business_rule_output_template` | texte |   | Modèle de la sortie d'une règle métier. Voir [règles métier](../21-business-rules.md). |
| `business_rule_service_notification_options` | liste |   | Remplace `notification_options` des services membres de la règle métier. |
| `business_rule_smart_notifications` | 0 ou 1 | `0` | 1 = pas de notification de la règle métier quand tous ses problèmes sont acquittés. |
| `check_command` | texte | `_internal_host_up` | Commande de check, puis ses arguments séparés par `!`. Avec `_internal_host_up`, l'hôte est toujours UP et rien n'est lancé. |
| `check_freshness` | 0 ou 1 | `0` | 1 = lancer `check_command` quand les résultats passifs n'arrivent plus. Ne vaut que si les checks passifs sont acceptés et les checks actifs désactivés. |
| `check_interval` | entier | `0` | Minutes entre deux checks quand l'état est UP, ou en panne confirmée (HARD). 0 = toutes les 5 minutes. |
| `check_period` | texte | toujours | Période pendant laquelle Shinken lance les checks actifs. |
| `checkmodulations` | liste |   | Objets [checkmodulation](objet-checkmodulation.md) : autre commande de check selon la période. |
| `contact_groups` | liste |   | Groupes de contacts, ajoutés à `contacts`. |
| `contacts` | liste |   | Contacts prévenus. Livestatus ne montre l'objet qu'à eux quand l'interface envoie un nom d'utilisateur. |
| `definition_order` | entier | `100` | Quand deux objets portent le même nom, celui qui a la valeur la plus basse est gardé. À égalité, voir `conflict_policy` dans [shinken.cfg](directives-shinken-cfg.md). |
| `display_name` | texte |   | Nom affiché dans les interfaces à la place du nom de l'objet. |
| `escalations` | liste |   | Objets [escalation](objet-escalation.md) appliqués. |
| `event_handler` | texte |   | Commande lancée à chaque échec non confirmé (SOFT), à la confirmation de la panne et au retour à la normale. Voir [event handlers](../14-flapping-et-event-handlers.md). |
| `event_handler_enabled` | 0 ou 1 | `0` | 1 = lancer `event_handler`. |
| `first_notification_delay` | entier | `0` | Minutes d'attente avant la première notification, comptées depuis l'état HARD. |
| `flap_detection_enabled` | 0 ou 1 | `1` | 1 = détecter les changements d'état trop fréquents. |
| `flap_detection_options` | liste | `o,d,u` | États comptés comme un changement : `o`, `d`, `u` pour un hôte ; `o`, `w`, `c`, `u` pour un service. |
| `freshness_threshold` | entier | `0` | Âge maximal du dernier résultat, en **secondes**. `additional_freshness_latency` s'y ajoute. 0 = pas de contrôle. |
| `high_flap_threshold` | entier | `50` | Pourcentage de changements d'état au-dessus duquel le flapping commence. -1 = seuil global de shinken.cfg. |
| `host_name` | texte | **obligatoire** | Nom unique de l'hôte. |
| `hostgroups` | liste |   | Groupes auxquels l'hôte appartient. |
| `icon_image` | texte |   | Image de l'objet, transmise par Livestatus aux interfaces. |
| `icon_image_alt` | texte |   | Texte de remplacement de `icon_image`. |
| `initial_output` | texte |   | Sortie affichée avant le premier check. |
| `initial_state` | caractère | `UP`, en attente | État supposé avant le premier check : `o`, `d`, `u` pour un hôte ; `o`, `w`, `c`, `u` pour un service. |
| `labels` | texte |   | Étiquettes utilisables dans une règle métier (`l:étiquette`). |
| `low_flap_threshold` | entier | `25` | Pourcentage de changements d'état sous lequel le flapping cesse. -1 = seuil global de shinken.cfg. |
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
| `notification_options` | liste | `d,u,r,f` | Événements notifiés. Hôte : `d` (DOWN), `u` (UNREACHABLE), `r` (retour), `f` (flapping), `s` (downtime), `n` (aucun). Service : `w`, `u`, `c`, `r`, `f`, `s`, `n`. |
| `notification_period` | texte | toujours | Période pendant laquelle les notifications partent. |
| `notifications_enabled` | 0 ou 1 | `1` | 1 = envoyer les notifications. |
| `obsess_over_host` | 0 ou 1 | `0` | 1 = lancer `ochp_command` après chaque check de l'hôte. Il faut aussi `obsess_over_hosts=1` dans shinken.cfg. |
| `parents` | liste |   | Hôtes parents dans le réseau. Un hôte en panne est UNREACHABLE, au lieu de DOWN, quand tous ses parents sont en panne. |
| `passive_checks_enabled` | 0 ou 1 | `1` | 1 = accepter les résultats envoyés de l'extérieur. |
| `poller_tag` | texte | `None` | Tag des pollers qui exécutent les checks. Il passe avant celui de la commande. |
| `priority` | entier | `100` | Ordre dans lequel les checks en attente sont donnés aux pollers : la valeur la plus basse d'abord. |
| `process_perf_data` | 0 ou 1 | `1` | 0 = les données de performance ne sont ni gardées, ni transmises aux modules. |
| `reactionner_tag` | texte | `None` | Tag des reactionners qui exécutent les event handlers et les notifications. Il passe avant celui de la commande. |
| `realm` | texte | realm par défaut | Realm qui supervise l'hôte. Voir [architecture distribuée](../20-architecture-distribuee.md). |
| `register` | 0 ou 1 | `1` | 0 = l'objet n'est qu'un modèle, il n'est pas créé. |
| `resultmodulations` | liste |   | Objets [resultmodulation](objet-resultmodulation.md) : autre code retour selon la période. |
| `retry_interval` | entier | `0` | Minutes entre deux checks pendant un problème pas encore confirmé (SOFT). 0 = comme `check_interval`. |
| `service_excludes` | liste |   | Services à ne pas créer sur cet hôte : noms, `r:expression régulière`, ou `*` pour tous. |
| `service_includes` | liste |   | Seuls ces services sont créés sur l'hôte. À ne pas écrire avec `service_excludes`, qui l'emporte sur les services d'un modèle. |
| `service_overrides` | liste |   | Change une directive d'un service de l'hôte : `service,directive valeur`. |
| `snapshot_command` | texte |   | Commande lancée pendant un problème, pour garder une trace (liste des processus, par exemple). Son résultat va aux modules du broker ; aucun module livré ne le garde. Voir [snapshots](../14-flapping-et-event-handlers.md#snapshots). |
| `snapshot_criteria` | liste | `d,u` | États pendant lesquels `snapshot_command` est lancée. |
| `snapshot_enabled` | 0 ou 1 | `0` | 1 = lancer `snapshot_command`. |
| `snapshot_interval` | entier | `5` | Minutes, au minimum, entre deux `snapshot_command`. |
| `snapshot_period` | texte |   | Période pendant laquelle `snapshot_command` peut être lancée. |
| `stalking_options` | liste |   | États pour lesquels tout changement de la sortie du check est écrit dans `schedulerd.log`. Hôte : `o` pour UP, `d` pour DOWN, `u` pour les seuls checks qui finissent par le code 3. Service : `o`, `w`, `c`, `u`. Voir [changements de texte](../14-flapping-et-event-handlers.md#changements-de-texte-stalking_options). |
| `statusmap_image` | texte |   | Image de l'hôte sur une carte, transmise par Livestatus aux interfaces. |
| `time_to_orphanage` | entier | `300` | Secondes après lesquelles un check envoyé, dont le résultat n'est pas revenu, est abandonné et relancé. 0 = jamais. Vaut aussi pour les event handlers et les notifications ; avec 0, une notification est quand même renvoyée après 300 secondes. |
| `trigger` | texte |   | Code Python lancé par le scheduler après chaque résultat, avec les droits du daemon. `\n` y marque une fin de ligne. Voir [triggers](../21-business-rules.md#calculer-un-état-en-python-triggers). |
| `trigger_broker_raise_enabled` | 0 ou 1 | `0` | 1 = le résultat n'est publié qu'après le passage du trigger. |
| `trigger_name` | texte |   | Nom d'un fichier `<nom>.trig` d'un dossier `triggers_dir`, lancé par le scheduler après chaque résultat, avec les droits du daemon. Voir [triggers](../21-business-rules.md#calculer-un-état-en-python-triggers). |
| `use` | liste |   | Modèles dont l'objet hérite, séparés par des virgules. Le premier est prioritaire. |
| `3d_coords` | texte |   | Position `x,y,z` de l'hôte, transmise par Livestatus (`x_3d`, `y_3d`, `z_3d`). |

## Directives sans effet

Shinken les accepte, mais rien ne les lit. `shinken-arbiter -v` avertit quand la valeur de `retain_nonstatus_information`, `retain_status_information` demande autre chose que ce qui est toujours fait.

| Directive | Remarque |
|---|---|
| `custom_views` |   |
| `failure_prediction_enabled` | Affiché par Livestatus, toujours à 0. |
| `icon_set` |   |
| `retain_nonstatus_information` | La rétention garde toujours les commentaires et les réglages : voir [rétention](../25-retention.md). |
| `retain_status_information` | La rétention garde toujours l'état : voir [rétention](../25-retention.md). |
| `trending_policies` |   |
| `vrml_image` |   |
| `2d_coords` |   |

Retour à l'[index de la référence](README.md).
