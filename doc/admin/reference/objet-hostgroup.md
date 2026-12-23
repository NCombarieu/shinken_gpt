<!-- Page générée par doc/tools/gen_reference.py : ne pas la modifier à la main. Les textes sont dans doc/tools/reference_texts.py. -->

# Groupe d'hôtes (hostgroup)

Directives d'un bloc `define hostgroup { ... }`. La colonne « Défaut » dit ce que vaut une directive absente ; vide = rien. « Obligatoire » : sans elle, la configuration est refusée. Elle peut venir d'un modèle (`use`).

| Directive | Type | Défaut | Effet |
|---|---|---|---|
| `action_url` | texte |   | Adresse d'une page d'action, affichée dans les interfaces. |
| `alias` | texte |   | Nom long, affiché dans les interfaces. |
| `definition_order` | entier | `100` | Quand deux objets portent le même nom, celui qui a la valeur la plus basse est gardé. À égalité, voir `conflict_policy` dans [shinken.cfg](directives-shinken-cfg.md). |
| `hostgroup_members` | texte |   | Autres groupes dont les hôtes sont ajoutés à celui-ci. |
| `hostgroup_name` | texte | **obligatoire** | Nom unique du groupe. |
| `members` | liste |   | Hôtes du groupe. `*` = tous. |
| `name` | texte |   | Nom du modèle, utilisé par `use` dans les autres objets. |
| `notes` | texte |   | Texte libre, affiché dans les interfaces. |
| `notes_url` | texte |   | Adresse d'une documentation, affichée dans les interfaces. |
| `realm` | texte |   | Realm donné aux hôtes du groupe qui n'en ont pas. |
| `register` | 0 ou 1 | `1` | 0 = l'objet n'est qu'un modèle, il n'est pas créé. |
| `use` | liste |   | Modèles dont l'objet hérite, séparés par des virgules. Le premier est prioritaire. |

Retour à l'[index de la référence](README.md).
