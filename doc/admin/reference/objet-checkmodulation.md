<!-- Page générée par doc/tools/gen_reference.py : ne pas la modifier à la main. Les textes sont dans doc/tools/reference_texts.py. -->

# Modulation de check (checkmodulation)

Directives d'un bloc `define checkmodulation { ... }`. La colonne « Défaut » dit ce que vaut une directive absente ; vide = rien. « Obligatoire » : sans elle, la configuration est refusée. Elle peut venir d'un modèle (`use`).

| Directive | Type | Défaut | Effet |
|---|---|---|---|
| `check_command` | texte | **obligatoire** | Commande qui remplace le `check_command` de l'objet. |
| `check_period` | texte | toujours | Période pendant laquelle la modulation s'applique. |
| `checkmodulation_name` | texte | **obligatoire** | Nom unique de l'objet. |
| `definition_order` | entier | `100` | Quand deux objets portent le même nom, celui qui a la valeur la plus basse est gardé. À égalité, voir `conflict_policy` dans [shinken.cfg](directives-shinken-cfg.md). |
| `name` | texte |   | Nom du modèle, utilisé par `use` dans les autres objets. |
| `register` | 0 ou 1 | `1` | 0 = l'objet n'est qu'un modèle, il n'est pas créé. |
| `use` | liste |   | Modèles dont l'objet hérite, séparés par des virgules. Le premier est prioritaire. |

Retour à l'[index de la référence](README.md).
