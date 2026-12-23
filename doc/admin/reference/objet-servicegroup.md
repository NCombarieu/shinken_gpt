<!-- Page générée par doc/tools/gen_reference.py : ne pas la modifier à la main. Les textes sont dans doc/tools/reference_texts.py. -->

# Groupe de services (servicegroup)

Directives d'un bloc `define servicegroup { ... }`. La colonne « Défaut » dit ce que vaut une directive absente ; vide = rien. « Obligatoire » : sans elle, la configuration est refusée. Elle peut venir d'un modèle (`use`).

| Directive | Type | Défaut | Effet |
|---|---|---|---|
| `action_url` | texte |   | Adresse d'une page d'action, affichée dans les interfaces. |
| `alias` | texte |   | Nom long, affiché dans les interfaces. |
| `definition_order` | entier | `100` | Quand deux objets portent le même nom, celui qui a la valeur la plus basse est gardé. À égalité, voir `conflict_policy` dans [shinken.cfg](directives-shinken-cfg.md). |
| `members` | liste |   | Services du groupe : `hôte,service,hôte,service`. |
| `name` | texte |   | Nom du modèle, utilisé par `use` dans les autres objets. |
| `notes` | texte |   | Texte libre, affiché dans les interfaces. |
| `notes_url` | texte |   | Adresse d'une documentation, affichée dans les interfaces. |
| `register` | 0 ou 1 | `1` | 0 = l'objet n'est qu'un modèle, il n'est pas créé. |
| `servicegroup_members` | texte |   | Autres groupes dont les services sont ajoutés à celui-ci. |
| `servicegroup_name` | texte | **obligatoire** | Nom unique du groupe. |
| `use` | liste |   | Modèles dont l'objet hérite, séparés par des virgules. Le premier est prioritaire. |

Retour à l'[index de la référence](README.md).
