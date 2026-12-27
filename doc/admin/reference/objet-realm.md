<!-- Page générée par doc/tools/gen_reference.py : ne pas la modifier à la main. Les textes sont dans doc/tools/reference_texts.py. -->

# Realm (realm)

Directives d'un bloc `define realm { ... }`. La colonne « Défaut » dit ce que vaut une directive absente ; vide = rien. « Obligatoire » : sans elle, la configuration est refusée. Elle peut venir d'un modèle (`use`).

| Directive | Type | Défaut | Effet |
|---|---|---|---|
| `broker_complete_links` | 0 ou 1 | `0` | 0 = chaque morceau de la configuration est confié à un seul broker du realm. 1 = tous les brokers du realm reçoivent tout. |
| `default` | 0 ou 1 | `0` | 1 = realm des hôtes et des daemons qui n'en nomment pas. Un seul realm doit l'avoir. |
| `definition_order` | entier | `100` | Quand deux objets portent le même nom, celui qui a la valeur la plus basse est gardé. À égalité, voir `conflict_policy` dans [shinken.cfg](directives-shinken-cfg.md). |
| `members` | liste |   | Valeur de la macro `$REALMMEMBERS$`. N'attache aucun hôte : utiliser la directive `realm` de l'hôte ou du groupe d'hôtes. |
| `name` | texte |   | Nom du modèle, utilisé par `use` dans les autres objets. |
| `realm_members` | liste |   | Realms contenus dans celui-ci. |
| `realm_name` | texte | **obligatoire** | Nom unique du realm. |
| `register` | 0 ou 1 | `1` | 0 = l'objet n'est qu'un modèle, il n'est pas créé. |
| `use` | liste |   | Modèles dont l'objet hérite, séparés par des virgules. Le premier est prioritaire. |

Retour à l'[index de la référence](README.md).
