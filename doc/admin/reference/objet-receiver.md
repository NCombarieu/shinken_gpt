<!-- Page générée par doc/tools/gen_reference.py : ne pas la modifier à la main. Les textes sont dans doc/tools/reference_texts.py. -->

# Daemon receiver (receiver)

Directives d'un bloc `define receiver { ... }`. La colonne « Défaut » dit ce que vaut une directive absente ; vide = rien. « Obligatoire » : sans elle, la configuration est refusée. Elle peut venir d'un modèle (`use`).

Cette déclaration est lue par l'arbiter, sauf mention contraire. Les options du processus lui-même sont dans `daemons/receiverd.ini` : voir [options des daemons](options-daemons-ini.md).

| Directive | Type | Défaut | Effet |
|---|---|---|---|
| `accept_passive_unknown_check_results` | 0 ou 1 | `0` | 1 = signaler aux modules du broker le résultat passif d'un hôte ou d'un service inconnu. Rien n'est créé. 0 = un avertissement dans le journal. |
| `address` | texte | `localhost` | Adresse à laquelle les autres daemons joignent celui-ci. Voir aussi `satellitemap`. |
| `check_interval` | entier | `60` | Secondes entre deux tests de vie du daemon par l'arbiter. |
| `data_timeout` | entier | `120` | Secondes d'attente d'un envoi de configuration ou de données. |
| `definition_order` | entier | `100` | Quand deux objets portent le même nom, celui qui a la valeur la plus basse est gardé. À égalité, voir `conflict_policy` dans [shinken.cfg](directives-shinken-cfg.md). |
| `direct_routing` | 0 ou 1 | `0` | 1 = envoyer les commandes directement au scheduler de l'hôte, sans passer par l'arbiter. |
| `harakiri_threshold` | texte |   | Mémoire au-delà de laquelle le daemon se remplace par un nouveau processus : `<n>`, `<n>K`, `<n>M` ou `<n>G`. Il faut `graceful_enabled=1` dans son fichier `.ini`. |
| `hard_ssl_name_check` | 0 ou 1 | `1` | 1 = refuser un certificat dont le nom n'est pas celui de `address`. |
| `manage_sub_realms` | 0 ou 1 | `1` | 1 = travailler aussi pour les realms contenus dans le sien. |
| `max_check_attempts` | entier | `3` | Nombre de tests de vie manqués, à la suite, avant que le daemon soit déclaré mort. |
| `modules` | liste |   | Modules chargés par le daemon : valeurs de `module_name`. |
| `name` | texte |   | Nom du modèle, utilisé par `use` dans les autres objets. |
| `port` | entier | `7772` | Port TCP du daemon, le même que dans son fichier `.ini`. Attention : la valeur par défaut est celle du broker, alors que `receiverd.ini` écoute sur 7773. L'écrire dans la déclaration. |
| `realm` | texte |   | Realm du daemon. |
| `receiver_name` | texte | **obligatoire** | Nom unique du daemon. |
| `register` | 0 ou 1 | `1` | 0 = l'objet n'est qu'un modèle, il n'est pas créé. |
| `satellitemap` | liste |   | Autre adresse à donner à ce daemon pour joindre un autre daemon : `nom=adresse:port`, séparés par des virgules. Utile derrière un NAT. |
| `spare` | 0 ou 1 | `0` | 1 = daemon de secours, utilisé quand un autre tombe. Voir [architecture distribuée](../20-architecture-distribuee.md). |
| `timeout` | entier | `3` | Secondes d'attente d'un test de vie. |
| `use` | liste |   | Modèles dont l'objet hérite, séparés par des virgules. Le premier est prioritaire. |
| `use_ssl` | 0 ou 1 | `0` | 1 = joindre ce daemon en HTTPS. Sans valeur ici, celle de shinken.cfg. Voir [sécurité](../../exploitation/09-securite.md). |
| `use_timezone` | texte | `use_timezone` de shinken.cfg | Fuseau horaire du daemon (`Europe/Paris`). |

## Directives sans effet

Shinken les accepte sans rien dire, mais rien ne les lit.

| Directive | Remarque |
|---|---|
| `manage_arbiters` | Seul un broker en tient compte. |
| `passive` |   |
| `polling_interval` |   |

Retour à l'[index de la référence](README.md).
