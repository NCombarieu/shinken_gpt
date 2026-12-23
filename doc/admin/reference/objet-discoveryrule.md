<!-- Page générée par doc/tools/gen_reference.py : ne pas la modifier à la main. Les textes sont dans doc/tools/reference_texts.py. -->

# Règle de découverte (discoveryrule)

Directives d'un bloc `define discoveryrule { ... }`. La colonne « Défaut » dit ce que vaut une directive absente ; vide = rien. « Obligatoire » : sans elle, la configuration est refusée. Elle peut venir d'un modèle (`use`).

Lu seulement par `shinken-discovery` : voir [découverte](../23-decouverte.md). Toute autre directive est une condition sur une donnée découverte (`openports ^80$`) ; `!clé` inverse la condition. `+clé` et `-clé` ajoutent ou retirent une valeur dans l'objet créé.

| Directive | Type | Défaut | Effet |
|---|---|---|---|
| `creation_type` | texte | `service` | Objet créé par la règle : `host` ou `service`. |
| `definition_order` | entier | `100` | Quand deux objets portent le même nom, celui qui a la valeur la plus basse est gardé. À égalité, voir `conflict_policy` dans [shinken.cfg](directives-shinken-cfg.md). |
| `discoveryrule_name` | texte | **obligatoire** | Nom unique de l'objet. |
| `discoveryrule_order` | entier | `0` | Ordre d'application des règles, croissant. |
| `name` | texte |   | Nom du modèle, utilisé par `use` dans les autres objets. |
| `register` | 0 ou 1 | `1` | 0 = l'objet n'est qu'un modèle, il n'est pas créé. |
| `use` | liste |   | Modèles dont l'objet hérite, séparés par des virgules. Le premier est prioritaire. |

Retour à l'[index de la référence](README.md).
