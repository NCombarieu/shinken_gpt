<!-- Page générée par doc/tools/gen_reference.py : ne pas la modifier à la main. Les textes sont dans doc/tools/reference_texts.py. -->

# Module (module)

Directives d'un bloc `define module { ... }`. La colonne « Défaut » dit ce que vaut une directive absente ; vide = rien. « Obligatoire » : sans elle, la configuration est refusée. Elle peut venir d'un modèle (`use`).

Un module a aussi ses propres paramètres : voir [paramètres des modules](parametres-modules.md). Il n'est chargé que si un daemon le nomme dans sa directive `modules`.

| Directive | Type | Défaut | Effet |
|---|---|---|---|
| `definition_order` | entier | `100` | Quand deux objets portent le même nom, celui qui a la valeur la plus basse est gardé. À égalité, voir `conflict_policy` dans [shinken.cfg](directives-shinken-cfg.md). |
| `module_name` | texte | **obligatoire** | Nom unique du module, à écrire dans la directive `modules` d'un daemon. |
| `module_type` | texte | **obligatoire** | Type du module. Il doit être celui que le module annonce, pas le nom de son dossier. `_` et `-` se valent. |
| `modules` | liste |   | Modules chargés par ce module (`logstore-sqlite` pour Livestatus). |
| `name` | texte |   | Nom du modèle, utilisé par `use` dans les autres objets. |
| `register` | 0 ou 1 | `1` | 0 = l'objet n'est qu'un modèle, il n'est pas créé. |
| `use` | liste |   | Modèles dont l'objet hérite, séparés par des virgules. Le premier est prioritaire. |

Retour à l'[index de la référence](README.md).
