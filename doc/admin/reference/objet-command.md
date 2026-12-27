<!-- Page générée par doc/tools/gen_reference.py : ne pas la modifier à la main. Les textes sont dans doc/tools/reference_texts.py. -->

# Commande (command)

Directives d'un bloc `define command { ... }`. La colonne « Défaut » dit ce que vaut une directive absente ; vide = rien. « Obligatoire » : sans elle, la configuration est refusée. Elle peut venir d'un modèle (`use`).

| Directive | Type | Défaut | Effet |
|---|---|---|---|
| `command_line` | texte | **obligatoire** | Ligne lancée par le poller ou le reactionner, une fois ses [macros](macros.md) remplacées. |
| `command_name` | texte | **obligatoire** | Nom unique de la commande. |
| `definition_order` | entier | `100` | Quand deux objets portent le même nom, celui qui a la valeur la plus basse est gardé. À égalité, voir `conflict_policy` dans [shinken.cfg](directives-shinken-cfg.md). |
| `enable_environment_macros` | 0 ou 1 | `0` | 1 = donner aussi les macros à cette commande dans ses variables d'environnement (`NAGIOS_*`). |
| `module_type` | texte | `fork` | Type du module qui exécute la commande. `fork` = un processus. Une `command_line` qui commence par `_xxx` prend le module `xxx`. |
| `name` | texte |   | Nom du modèle, utilisé par `use` dans les autres objets. |
| `poller_tag` | texte | `None` | Tag des pollers qui exécutent la commande, sauf si l'hôte ou le service a le sien. |
| `priority` | entier | `100` | Ordre dans lequel les checks en attente sont donnés aux pollers : la valeur la plus basse d'abord. Celle de l'hôte ou du service passe avant. |
| `reactionner_tag` | texte | `None` | Tag des reactionners qui exécutent la commande, sauf si l'hôte ou le service a le sien. |
| `register` | 0 ou 1 | `1` | 0 = l'objet n'est qu'un modèle, il n'est pas créé. |
| `timeout` | entier | `-1` | Durée maximale en secondes. -1 = limite de shinken.cfg. |
| `use` | liste |   | Modèles dont l'objet hérite, séparés par des virgules. Le premier est prioritaire. |

Retour à l'[index de la référence](README.md).
