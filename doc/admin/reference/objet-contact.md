<!-- Page générée par doc/tools/gen_reference.py : ne pas la modifier à la main. Les textes sont dans doc/tools/reference_texts.py. -->

# Contact (contact)

Directives d'un bloc `define contact { ... }`. La colonne « Défaut » dit ce que vaut une directive absente ; vide = rien. « Obligatoire » : sans elle, la configuration est refusée. Elle peut venir d'un modèle (`use`).

Avec `notificationways`, les directives `host_notification_*` et `service_notification_*` du contact ne sont pas nécessaires.

Une directive qui commence par `_` est une macro personnalisée : voir [macros](macros.md).

| Directive | Type | Défaut | Effet |
|---|---|---|---|
| `address1` | texte | `none` | Autre moyen de joindre le contact (`$CONTACTADDRESS1$`). |
| `address2` | texte | `none` | Autre moyen de joindre le contact (`$CONTACTADDRESS2$`). |
| `address3` | texte | `none` | Autre moyen de joindre le contact (`$CONTACTADDRESS3$`). |
| `address4` | texte | `none` | Autre moyen de joindre le contact (`$CONTACTADDRESS4$`). |
| `address5` | texte | `none` | Autre moyen de joindre le contact (`$CONTACTADDRESS5$`). |
| `address6` | texte | `none` | Autre moyen de joindre le contact (`$CONTACTADDRESS6$`). |
| `alias` | texte | `none` | Nom long du contact. Thruk l'écrit comme auteur de ses commandes. Sans lui (`none`), c'est `contact_name`. |
| `can_submit_commands` | 0 ou 1 | `0` | Transmis par Livestatus : une interface comme Thruk peut s'en servir pour autoriser les commandes. Shinken ne le vérifie pas. |
| `contact_name` | texte | **obligatoire** | Nom unique du contact. Le même que son compte dans Thruk. |
| `contactgroups` | liste |   | Groupes auxquels le contact appartient. |
| `definition_order` | entier | `100` | Quand deux objets portent le même nom, celui qui a la valeur la plus basse est gardé. À égalité, voir `conflict_policy` dans [shinken.cfg](directives-shinken-cfg.md). |
| `email` | texte | `none` | Adresse électronique (`$CONTACTEMAIL$`). |
| `host_notification_commands` | liste | **obligatoire**, sauf avec `notificationways` | Commandes lancées pour une notification d'hôte. |
| `host_notification_options` | liste | aucun événement | Événements d'hôte notifiés : `d` (DOWN), `u` (UNREACHABLE), `r` (retour), `f` (flapping), `s` (downtime), `n` (aucun). |
| `host_notification_period` | texte | **obligatoire**, sauf avec `notificationways` | Période des notifications d'hôte. |
| `host_notifications_enabled` | 0 ou 1 | `1` | 0 = aucune notification d'hôte. |
| `is_admin` | 0 ou 1 | `0` | Droits d'administration dans une interface externe. Sans effet avec les modules livrés. |
| `min_business_impact` | entier | `0` | Importance métier minimale des objets notifiés. |
| `name` | texte |   | Nom du modèle, utilisé par `use` dans les autres objets. |
| `notificationways` | liste |   | Objets [notificationway](objet-notificationway.md) du contact. |
| `pager` | texte | `none` | Numéro de téléphone (`$CONTACTPAGER$`). |
| `password` | texte | `NOPASSWORDSET` | Mot de passe pour une interface qui lit les contacts de Shinken. Aucun module livré ne le lit : ne pas y mettre un vrai mot de passe. |
| `register` | 0 ou 1 | `1` | 0 = l'objet n'est qu'un modèle, il n'est pas créé. |
| `service_notification_commands` | liste | **obligatoire**, sauf avec `notificationways` | Commandes lancées pour une notification de service. |
| `service_notification_options` | liste | aucun événement | Événements de service notifiés : `w` (WARNING), `u` (UNKNOWN), `c` (CRITICAL), `r` (retour), `f` (flapping), `s` (downtime), `n` (aucun). |
| `service_notification_period` | texte | **obligatoire**, sauf avec `notificationways` | Période des notifications de service. |
| `service_notifications_enabled` | 0 ou 1 | `1` | 0 = aucune notification de service. |
| `use` | liste |   | Modèles dont l'objet hérite, séparés par des virgules. Le premier est prioritaire. |

## Directives sans effet

Shinken les accepte, mais rien ne les lit. `shinken-arbiter -v` avertit quand la valeur de `retain_status_information` demande autre chose que ce qui est toujours fait.

| Directive | Remarque |
|---|---|
| `expert` |   |
| `retain_status_information` | La rétention garde toujours les réglages du contact. |

Retour à l'[index de la référence](README.md).
