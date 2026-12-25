<!-- Page générée par doc/tools/gen_reference.py : ne pas la modifier à la main. Les textes sont dans doc/tools/reference_texts.py. -->

# Modulation de résultat (resultmodulation)

Directives d'un bloc `define resultmodulation { ... }`. La colonne « Défaut » dit ce que vaut une directive absente ; vide = rien. « Obligatoire » : sans elle, la configuration est refusée. Elle peut venir d'un modèle (`use`).

| Directive | Type | Défaut | Effet |
|---|---|---|---|
| `definition_order` | entier | `100` | Quand deux objets portent le même nom, celui qui a la valeur la plus basse est gardé. À égalité, voir `conflict_policy` dans [shinken.cfg](directives-shinken-cfg.md). |
| `exit_code_modulation` | entier |   | Code retour donné à la place. |
| `exit_codes_match` | liste d'entiers |   | Codes retour remplacés, séparés par des virgules. |
| `modulation_period` | texte | toujours | Période pendant laquelle la modulation s'applique. |
| `name` | texte |   | Nom du modèle, utilisé par `use` dans les autres objets. |
| `register` | 0 ou 1 | `1` | 0 = l'objet n'est qu'un modèle, il n'est pas créé. |
| `resultmodulation_name` | texte | **obligatoire** | Nom unique de l'objet. |
| `use` | liste |   | Modèles dont l'objet hérite, séparés par des virgules. Le premier est prioritaire. |

Retour à l'[index de la référence](README.md).
