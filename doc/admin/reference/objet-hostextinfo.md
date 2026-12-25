<!-- Page générée par doc/tools/gen_reference.py : ne pas la modifier à la main. Les textes sont dans doc/tools/reference_texts.py. -->

# Informations étendues d'hôte (hostextinfo)

Directives d'un bloc `define hostextinfo { ... }`. La colonne « Défaut » dit ce que vaut une directive absente ; vide = rien. « Obligatoire » : sans elle, la configuration est refusée. Elle peut venir d'un modèle (`use`).

Forme héritée de Nagios. Ces directives s'écrivent aussi sur l'hôte, dont la valeur est prioritaire.

| Directive | Type | Défaut | Effet |
|---|---|---|---|
| `definition_order` | entier | `100` | Quand deux objets portent le même nom, celui qui a la valeur la plus basse est gardé. À égalité, voir `conflict_policy` dans [shinken.cfg](directives-shinken-cfg.md). |
| `host_name` | texte | bloc ignoré, avec un avertissement | Hôte complété, un seul : une liste est ignorée, sans avertissement. |
| `icon_image` | texte |   | Image de l'objet, transmise par Livestatus aux interfaces. |
| `icon_image_alt` | texte |   | Texte de remplacement de `icon_image`. |
| `name` | texte |   | Nom du modèle, utilisé par `use` dans les autres objets. |
| `notes` | texte |   | Texte libre, affiché dans les interfaces. |
| `notes_url` | texte |   | Adresse d'une documentation, affichée dans les interfaces. |
| `register` | 0 ou 1 | `1` | 0 = l'objet n'est qu'un modèle, il n'est pas créé. |
| `statusmap_image` | texte |   | Image de l'hôte sur une carte, transmise par Livestatus aux interfaces. |
| `use` | liste |   | Modèles dont l'objet hérite, séparés par des virgules. Le premier est prioritaire. |
| `3d_coords` | texte |   | Position `x,y,z` de l'hôte, transmise par Livestatus (`x_3d`, `y_3d`, `z_3d`). |

## Directives sans effet

Shinken les accepte, mais rien ne les lit.

| Directive | Remarque |
|---|---|
| `vrml_image` |   |
| `2d_coords` |   |

Retour à l'[index de la référence](README.md).
