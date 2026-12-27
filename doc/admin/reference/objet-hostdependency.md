<!-- Page générée par doc/tools/gen_reference.py : ne pas la modifier à la main. Les textes sont dans doc/tools/reference_texts.py. -->

# Dépendance d'hôte (hostdependency)

Directives d'un bloc `define hostdependency { ... }`. La colonne « Défaut » dit ce que vaut une directive absente ; vide = rien. « Obligatoire » : sans elle, la configuration est refusée. Elle peut venir d'un modèle (`use`).

`host_name` ou `hostgroup_name` désigne le maître ; `dependent_host_name` ou `dependent_hostgroup_name`, le dépendant. Voir [dépendances et escalades](../13-dependances-escalades.md).

| Directive | Type | Défaut | Effet |
|---|---|---|---|
| `definition_order` | entier | `100` | Quand deux objets portent le même nom, celui qui a la valeur la plus basse est gardé. À égalité, voir `conflict_policy` dans [shinken.cfg](directives-shinken-cfg.md). |
| `dependency_period` | texte |   | Période pendant laquelle la dépendance s'applique. |
| `dependent_host_name` | texte | **obligatoire**, ou `dependent_hostgroup_name` | Hôtes dépendants. |
| `dependent_hostgroup_name` | texte |   | Groupes d'hôtes dépendants. |
| `execution_failure_criteria` | liste | `n` | États du maître qui suspendent les checks du dépendant : `o`, `d`, `u`, `p` (en attente), `n` (aucun). |
| `host_name` | texte | **obligatoire**, ou `hostgroup_name` | Hôtes maîtres. |
| `hostgroup_name` | texte |   | Groupes d'hôtes maîtres. |
| `inherits_parent` | 0 ou 1 | `0` | 1 = le dépendant suit aussi les dépendances du maître, pour ses checks seulement. |
| `name` | texte |   | Nom du modèle, utilisé par `use` dans les autres objets. |
| `notification_failure_criteria` | liste | `n` | États du maître qui suspendent les notifications du dépendant. Mêmes lettres que `execution_failure_criteria`. |
| `register` | 0 ou 1 | `1` | 0 = l'objet n'est qu'un modèle, il n'est pas créé. |
| `use` | liste |   | Modèles dont l'objet hérite, séparés par des virgules. Le premier est prioritaire. |

Retour à l'[index de la référence](README.md).
