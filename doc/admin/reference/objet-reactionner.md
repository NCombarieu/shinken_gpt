<!-- Page générée par doc/tools/gen_reference.py : ne pas la modifier à la main. Les textes sont dans doc/tools/reference_texts.py. -->

# Daemon reactionner (reactionner)

Directives d'un bloc `define reactionner { ... }`. La colonne « Défaut » dit ce que vaut une directive absente ; vide = rien. « Obligatoire » : sans elle, la configuration est refusée. Elle peut venir d'un modèle (`use`).

Cette déclaration est lue par l'arbiter, sauf mention contraire. Les options du processus lui-même sont dans `daemons/reactionnerd.ini` : voir [options des daemons](options-daemons-ini.md).

| Directive | Type | Défaut | Effet |
|---|---|---|---|
| `address` | texte | `localhost` | Adresse à laquelle les autres daemons joignent celui-ci. Voir aussi `satellitemap`. |
| `check_interval` | entier | `60` | Secondes entre deux tests de vie du daemon par l'arbiter. |
| `data_timeout` | entier | `120` | Secondes d'attente d'un envoi de configuration ou de données. |
| `definition_order` | entier | `100` | Quand deux objets portent le même nom, celui qui a la valeur la plus basse est gardé. À égalité, voir `conflict_policy` dans [shinken.cfg](directives-shinken-cfg.md). |
| `harakiri_threshold` | texte |   | Mémoire au-delà de laquelle le daemon se remplace par un nouveau processus : `<n>`, `<n>K`, `<n>M` ou `<n>G`. Il faut `graceful_enabled=1` dans son fichier `.ini`. |
| `hard_ssl_name_check` | 0 ou 1 | `1` | 1 = refuser un certificat dont le nom n'est pas celui de `address`. |
| `manage_sub_realms` | 0 ou 1 | `1` | 1 = travailler aussi pour les realms contenus dans le sien. |
| `max_check_attempts` | entier | `3` | Nombre de tests de vie manqués, à la suite, avant que le daemon soit déclaré mort. |
| `max_q_size` | entier | `0` | Nombre maximal d'actions en attente dans le daemon. 0 = calculé avec `q_factor`. |
| `max_workers` | entier | `30` | Nombre de processus qui exécutent les commandes, pour chaque module d'exécution. 0 = un par processeur. |
| `modules` | liste |   | Modules chargés par le daemon : valeurs de `module_name`. |
| `name` | texte |   | Nom du modèle, utilisé par `use` dans les autres objets. |
| `passive` | 0 ou 1 | `0` | 1 = le daemon n'ouvre aucune connexion : ce sont les schedulers qui lui apportent le travail et reprennent les résultats. |
| `polling_interval` | entier | `1` | Secondes entre deux demandes de travail aux schedulers. Un daemon inoccupé attend jusqu'à 5 fois plus. |
| `port` | entier | `7769` | Port TCP du daemon, le même que dans son fichier `.ini`. |
| `processes_by_worker` | entier | `256` | Nombre de commandes qu'un processus mène en même temps. |
| `q_factor` | entier | `0` | Sans `max_q_size`, la limite est `q_factor` × nombre de processus × `processes_by_worker`. 0 = pas de limite. |
| `reactionner_name` | texte | **obligatoire** | Nom unique du daemon. |
| `reactionner_tags` | liste | `None` | Tags servis par ce reactionner. `None` = les actions sans tag. |
| `realm` | texte | realm par défaut | Realm du daemon. |
| `register` | 0 ou 1 | `1` | 0 = l'objet n'est qu'un modèle, il n'est pas créé. |
| `results_batch` | entier | `0` | Nombre maximal de résultats envoyés en une requête. 0 = tous. |
| `satellitemap` | liste |   | Autre adresse à donner à ce daemon pour joindre un autre daemon : `nom=adresse:port`, séparés par des virgules. Utile derrière un NAT. |
| `spare` | 0 ou 1 | `0` | 1 = daemon de secours, utilisé quand un autre tombe. Voir [architecture distribuée](../20-architecture-distribuee.md). |
| `timeout` | entier | `3` | Secondes d'attente d'un test de vie. |
| `use` | liste |   | Modèles dont l'objet hérite, séparés par des virgules. Le premier est prioritaire. |
| `use_ssl` | 0 ou 1 | `0` | 1 = joindre ce daemon en HTTPS. Sans valeur ici, celle de shinken.cfg. Voir [sécurité](../../exploitation/09-securite.md). |
| `use_timezone` | texte | `use_timezone` de shinken.cfg | Fuseau horaire du daemon (`Europe/Paris`). |

## Directives sans effet

Shinken les accepte, mais rien ne les lit. `shinken-arbiter -v` avertit quand la valeur de `min_workers` demande autre chose que ce qui est toujours fait.

| Directive | Remarque |
|---|---|
| `manage_arbiters` | Seul un broker en tient compte. |
| `min_workers` | Le daemon lance toujours `max_workers` processus. |

Retour à l'[index de la référence](README.md).
