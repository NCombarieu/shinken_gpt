<!-- Page générée par doc/tools/gen_reference.py : ne pas la modifier à la main. Les textes sont dans doc/tools/reference_texts.py. -->

# Mode de notification (notificationway)

Directives d'un bloc `define notificationway { ... }`. La colonne « Défaut » dit ce que vaut une directive absente ; vide = rien. « Obligatoire » : sans elle, la configuration est refusée. Elle peut venir d'un modèle (`use`).

| Directive | Type | Défaut | Effet |
|---|---|---|---|
| `definition_order` | entier | `100` | Quand deux objets portent le même nom, celui qui a la valeur la plus basse est gardé. À égalité, voir `conflict_policy` dans [shinken.cfg](directives-shinken-cfg.md). |
| `host_notification_commands` | liste | **obligatoire** | Commandes lancées pour une notification d'hôte. |
| `host_notification_options` | liste | aucun événement | Événements d'hôte notifiés : `d` (DOWN), `u` (UNREACHABLE), `r` (retour), `f` (flapping), `s` (downtime), `n` (aucun). |
| `host_notification_period` | texte | **obligatoire** | Période des notifications d'hôte. |
| `host_notifications_enabled` | 0 ou 1 | `1` | 0 = aucune notification d'hôte. |
| `min_business_impact` | entier | `0` | Importance métier minimale des objets notifiés. |
| `name` | texte |   | Nom du modèle, utilisé par `use` dans les autres objets. |
| `notificationway_name` | texte | **obligatoire** | Nom unique du mode de notification. |
| `register` | 0 ou 1 | `1` | 0 = l'objet n'est qu'un modèle, il n'est pas créé. |
| `service_notification_commands` | liste | **obligatoire** | Commandes lancées pour une notification de service. |
| `service_notification_options` | liste | aucun événement | Événements de service notifiés : `w` (WARNING), `u` (UNKNOWN), `c` (CRITICAL), `r` (retour), `f` (flapping), `s` (downtime), `n` (aucun). |
| `service_notification_period` | texte | **obligatoire** | Période des notifications de service. |
| `service_notifications_enabled` | 0 ou 1 | `1` | 0 = aucune notification de service. |
| `use` | liste |   | Modèles dont l'objet hérite, séparés par des virgules. Le premier est prioritaire. |

Retour à l'[index de la référence](README.md).
