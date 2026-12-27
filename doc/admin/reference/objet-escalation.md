<!-- Page générée par doc/tools/gen_reference.py : ne pas la modifier à la main. Les textes sont dans doc/tools/reference_texts.py. -->

# Escalade (escalation)

Directives d'un bloc `define escalation { ... }`. La colonne « Défaut » dit ce que vaut une directive absente ; vide = rien. « Obligatoire » : sans elle, la configuration est refusée. Elle peut venir d'un modèle (`use`).

Il faut le couple `first_notification`, `last_notification`, ou le couple `first_notification_time`, `last_notification_time`. Une escalade s'applique aux objets qui la nomment dans `escalations`.

Les durées en minutes sont comptées en unités de `interval_length` secondes ([shinken.cfg](directives-shinken-cfg.md)) : 60 par défaut.

| Directive | Type | Défaut | Effet |
|---|---|---|---|
| `contact_groups` | liste |   | Groupes de contacts, ajoutés à `contacts`. |
| `contacts` | liste |   | Contacts prévenus pendant l'escalade. |
| `definition_order` | entier | `100` | Quand deux objets portent le même nom, celui qui a la valeur la plus basse est gardé. À égalité, voir `conflict_policy` dans [shinken.cfg](directives-shinken-cfg.md). |
| `escalation_name` | texte | **obligatoire** | Nom unique de l'escalade. |
| `escalation_options` | liste | `d,u,r,w,c` | États concernés : `d`, `u`, `r` pour un hôte ; `w`, `u`, `c`, `r` pour un service. |
| `escalation_period` | texte |   | Période pendant laquelle l'escalade s'applique. |
| `first_notification` | entier | **obligatoire**, par couple | Numéro de la première notification concernée. |
| `first_notification_time` | entier | **obligatoire**, par couple | Minutes de problème à partir desquelles l'escalade s'applique. |
| `last_notification` | entier | **obligatoire**, par couple | Numéro de la dernière notification concernée. 0 = sans fin. |
| `last_notification_time` | entier | **obligatoire**, par couple | Minutes de problème après lesquelles l'escalade cesse. 0 = sans fin. |
| `name` | texte |   | Nom du modèle, utilisé par `use` dans les autres objets. |
| `notification_interval` | entier | `-1` | Minutes entre deux rappels pendant l'escalade. -1 = valeur de l'objet. |
| `register` | 0 ou 1 | `1` | 0 = l'objet n'est qu'un modèle, il n'est pas créé. |
| `use` | liste |   | Modèles dont l'objet hérite, séparés par des virgules. Le premier est prioritaire. |

Retour à l'[index de la référence](README.md).
