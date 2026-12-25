<!-- Page générée par doc/tools/gen_reference.py : ne pas la modifier à la main. Les textes sont dans doc/tools/reference_texts.py. -->

# Daemon scheduler (scheduler)

Directives d'un bloc `define scheduler { ... }`. La colonne « Défaut » dit ce que vaut une directive absente ; vide = rien. « Obligatoire » : sans elle, la configuration est refusée. Elle peut venir d'un modèle (`use`).

Cette déclaration est lue par l'arbiter, sauf mention contraire. Les options du processus lui-même sont dans `daemons/schedulerd.ini` : voir [options des daemons](options-daemons-ini.md).

| Directive | Type | Défaut | Effet |
|---|---|---|---|
| `accept_passive_unknown_check_results` | 0 ou 1 | `0` | 1 = signaler aux modules du broker le résultat passif d'un hôte ou d'un service inconnu. Rien n'est créé. 0 = un avertissement dans le journal. |
| `address` | texte | `localhost` | Adresse à laquelle les autres daemons joignent celui-ci. Voir aussi `satellitemap`. |
| `check_interval` | entier | `60` | Secondes entre deux tests de vie du daemon par l'arbiter. |
| `data_timeout` | entier | `120` | Secondes d'attente d'un envoi de configuration ou de données. |
| `definition_order` | entier | `100` | Quand deux objets portent le même nom, celui qui a la valeur la plus basse est gardé. À égalité, voir `conflict_policy` dans [shinken.cfg](directives-shinken-cfg.md). |
| `harakiri_threshold` | texte |   | Mémoire au-delà de laquelle le daemon se remplace par un nouveau processus : `<n>`, `<n>K`, `<n>M` ou `<n>G`. Il faut `graceful_enabled=1` dans son fichier `.ini`. |
| `hard_ssl_name_check` | 0 ou 1 | `1` | 1 = refuser un certificat dont le nom n'est pas celui de `address`. |
| `max_check_attempts` | entier | `3` | Nombre de tests de vie manqués, à la suite, avant que le daemon soit déclaré mort. |
| `modules` | liste |   | Modules chargés par le daemon : valeurs de `module_name`. |
| `name` | texte |   | Nom du modèle, utilisé par `use` dans les autres objets. |
| `port` | entier | `7768` | Port TCP du daemon, le même que dans son fichier `.ini`. |
| `realm` | texte | realm par défaut | Realm du daemon. |
| `register` | 0 ou 1 | `1` | 0 = l'objet n'est qu'un modèle, il n'est pas créé. |
| `satellitemap` | liste |   | Autre adresse à donner à ce daemon pour joindre un autre daemon : `nom=adresse:port`, séparés par des virgules. Utile derrière un NAT. |
| `scheduler_name` | texte | **obligatoire** | Nom unique du daemon. |
| `skip_initial_broks` | 0 ou 1 | `0` | 1 = ne pas envoyer l'état de tous les objets à un broker qui se connecte. Les interfaces restent alors incomplètes jusqu'aux checks suivants. |
| `spare` | 0 ou 1 | `0` | 1 = daemon de secours, utilisé quand un autre tombe. Voir [architecture distribuée](../20-architecture-distribuee.md). |
| `timeout` | entier | `3` | Secondes d'attente d'un test de vie. |
| `use` | liste |   | Modèles dont l'objet hérite, séparés par des virgules. Le premier est prioritaire. |
| `use_ssl` | 0 ou 1 | `0` | 1 = joindre ce daemon en HTTPS. Sans valeur ici, celle de shinken.cfg. Voir [sécurité](../../exploitation/09-securite.md). |
| `use_timezone` | texte | `use_timezone` de shinken.cfg | Fuseau horaire du daemon (`Europe/Paris`). |
| `weight` | entier | `1` | Part des hôtes du realm confiée à ce scheduler, comparée au poids des autres. 0 = aucun hôte ; un realm ne peut pas n'avoir que des poids 0. |

## Directives sans effet

Shinken les accepte, mais rien ne les lit.

| Directive | Remarque |
|---|---|
| `manage_arbiters` | Seul un broker en tient compte. |
| `manage_sub_realms` |   |
| `passive` | `passive` se règle sur les pollers et les reactionners. |
| `polling_interval` |   |

Retour à l'[index de la référence](README.md).
