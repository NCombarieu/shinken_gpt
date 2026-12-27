<!-- Page générée par doc/tools/gen_reference.py : ne pas la modifier à la main. Les textes sont dans doc/tools/reference_texts.py. -->

# Période de temps (timeperiod)

Directives d'un bloc `define timeperiod { ... }`. La colonne « Défaut » dit ce que vaut une directive absente ; vide = rien. « Obligatoire » : sans elle, la configuration est refusée. Elle peut venir d'un modèle (`use`).

Les plages s'écrivent sans nom de directive : `monday 09:00-18:00`, `2027-03-29 00:00-24:00`, `day 1 08:00-12:00`, `2027-01-04 / 7 08:00-12:00` (tous les 7 jours). Une ligne illisible donne l'avertissement « invalid entry » et n'est pas appliquée.

| Directive | Type | Défaut | Effet |
|---|---|---|---|
| `alias` | texte |   | Nom long de la période. |
| `dateranges` | liste |   | Plages de dates et d'heures : voir plus haut. |
| `definition_order` | entier | `100` | Quand deux objets portent le même nom, celui qui a la valeur la plus basse est gardé. À égalité, voir `conflict_policy` dans [shinken.cfg](directives-shinken-cfg.md). |
| `exclude` | liste |   | Périodes retirées de celle-ci (jours fériés, par exemple). |
| `name` | texte |   | Nom du modèle, utilisé par `use` dans les autres objets. |
| `register` | entier | `1` | 0 = l'objet n'est qu'un modèle, il n'est pas créé. |
| `timeperiod_name` | texte | **obligatoire** | Nom unique de la période. |
| `use` | texte |   | Modèles dont l'objet hérite, séparés par des virgules. Le premier est prioritaire. |

Retour à l'[index de la référence](README.md).
