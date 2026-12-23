<!-- Page générée par doc/tools/gen_reference.py : ne pas la modifier à la main. Les textes sont dans doc/tools/reference_texts.py. -->

# Daemon arbiter (arbiter)

Directives d'un bloc `define arbiter { ... }`. La colonne « Défaut » dit ce que vaut une directive absente ; vide = rien. « Obligatoire » : sans elle, la configuration est refusée. Elle peut venir d'un modèle (`use`).

L'arbiter n'a pas de fichier `daemons/*.ini` : ses autres options sont dans [shinken.cfg](directives-shinken-cfg.md).

| Directive | Type | Défaut | Effet |
|---|---|---|---|
| `address` | texte | `localhost` | Adresse à laquelle les autres daemons joignent celui-ci. Voir aussi `satellitemap`. |
| `arbiter_name` | texte | **obligatoire** | Nom unique du daemon. |
| `check_interval` | entier | `60` | Secondes entre deux tests de vie du daemon par l'arbiter. |
| `data_timeout` | entier | `120` | Secondes d'attente d'un envoi de configuration ou de données. |
| `definition_order` | entier | `100` | Quand deux objets portent le même nom, celui qui a la valeur la plus basse est gardé. À égalité, voir `conflict_policy` dans [shinken.cfg](directives-shinken-cfg.md). |
| `hard_ssl_name_check` | 0 ou 1 | `1` | 1 = refuser un certificat dont le nom n'est pas celui de `address`. |
| `host_name` | texte | nom de la machine | Nom de la machine de l'arbiter, comparé à celui du système. Il sert à un arbiter pour savoir laquelle des déclarations est la sienne, sauf s'il est lancé avec `-n <arbiter_name>`. |
| `max_check_attempts` | entier | `3` | Nombre de tests de vie manqués, à la suite, avant que le daemon soit déclaré mort. |
| `modules` | liste |   | Modules chargés par le daemon : valeurs de `module_name`. |
| `name` | texte |   | Nom du modèle, utilisé par `use` dans les autres objets. |
| `port` | entier | `7770` | Port TCP sur lequel l'arbiter écoute. |
| `register` | 0 ou 1 | `1` | 0 = l'objet n'est qu'un modèle, il n'est pas créé. |
| `satellitemap` | liste |   | Autre adresse à donner à ce daemon pour joindre un autre daemon : `nom=adresse:port`, séparés par des virgules. Utile derrière un NAT. |
| `spare` | 0 ou 1 | `0` | 1 = daemon de secours, utilisé quand un autre tombe. Voir [architecture distribuée](../20-architecture-distribuee.md). |
| `timeout` | entier | `3` | Secondes d'attente d'un test de vie. |
| `use` | liste |   | Modèles dont l'objet hérite, séparés par des virgules. Le premier est prioritaire. |
| `use_ssl` | 0 ou 1 | `0` | 1 = joindre ce daemon en HTTPS. Sans valeur ici, celle de shinken.cfg. Voir [sécurité](../../exploitation/09-securite.md). |

## Directives sans effet

Shinken les accepte sans rien dire, mais rien ne les lit.

| Directive | Remarque |
|---|---|
| `manage_arbiters` | Seul un broker en tient compte. |
| `manage_sub_realms` |   |
| `passive` |   |
| `polling_interval` |   |
| `realm` | L'arbiter gère tous les realms. |
| `use_timezone` | Utiliser `use_timezone` de shinken.cfg. |

Retour à l'[index de la référence](README.md).
