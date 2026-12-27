<!-- Page générée par doc/tools/gen_reference.py : ne pas la modifier à la main. Les textes sont dans doc/tools/reference_texts.py. -->

# Paramètres des modules

Paramètres des modules livrés. Ils s'écrivent dans le bloc `define module` du module, avec `module_name` et `module_type` : voir [module](objet-module.md). Les fichiers sont dans `etc/modules/`. L'arbiter les lit et envoie les paramètres au daemon : après une modification, redémarrer l'arbiter, puis le daemon qui charge le module.

Aucun autre module n'est livré. En particulier, `webui`, `syslog`, `simple_log`, `graphite` et `nsca` n'existent pas dans cette version.

## livestatus

Répond aux requêtes de Thruk et des autres interfaces. Voir [Livestatus](../26-livestatus.md).

Fichier : `etc/modules/livestatus.cfg`. Chargé par : broker.

| Paramètre | Défaut | Effet |
|---|---|---|
| `host` | `127.0.0.1` | Adresse d'écoute. `*` = toutes. Livestatus n'authentifie personne : ne pas l'ouvrir hors du réseau de supervision. |
| `port` |   | Port TCP. Sans valeur, ou `none` : pas d'écoute TCP. |
| `socket` |   | Socket Unix. Sans valeur, ou `none` : pas de socket. |
| `socket_mode` | `0660` | Droits de la socket Unix, en octal. |
| `allowed_hosts` |   | Adresses ou réseaux IPv4 et IPv6 acceptés, séparés par des virgules. Vide = tous. Une valeur invalide empêche le module de démarrer. |
| `allow_commands` | `1` | 0 = refuser les commandes externes. |
| `max_connections` | `200` | Nombre maximal de connexions ouvertes. |
| `max_request_size` | `1048576` | Taille maximale d'une requête, en octets. |
| `idle_timeout` | `300` | Secondes sans activité avant de fermer une connexion. |
| `max_wait_time` | `3600` | Secondes d'attente au plus pour une requête avec `WaitTrigger`. |
| `max_regex_length` | `2048` | Longueur maximale d'une expression régulière dans un filtre. |
| `service_authorization` | `loose` | `loose` = un contact de l'hôte voit aussi ses services. `strict` = il faut être contact du service. |
| `group_authorization` | `strict` | `strict` = un groupe n'est montré qu'à un contact de tous ses membres. `loose` = un seul membre suffit. |
| `require_authuser` | `0` | 1 = refuser une requête sans en-tête `AuthUser`. Pas avec Thruk, qui ne l'envoie pas. |
| `query_cache` | `0` | 1 = garder le résultat des requêtes répétées. |
| `pnp_path` |   | Dossier des graphiques PNP4Nagios, pour la colonne `pnpgraph_present`. |
| `modules` |   | Module qui garde l'historique : `logstore-sqlite` ou `logstore-null`. |
| `database_file`, `archive_path`, `max_logs_age` |   | Ancienne forme : paramètres de `logstore_sqlite`, lus quand `modules` ne donne aucun de ces deux modules. `database_file` est alors obligatoire. |
| `debug` |   | Fichier où le module écrit aussi sa sortie standard et ses erreurs. |

## logstore\_sqlite

Garde l'historique lu par la table `log` de Livestatus dans une base SQLite.

Fichier : `etc/modules/logstore-sqlite.cfg`. Chargé par : livestatus.

| Paramètre | Défaut | Effet |
|---|---|---|
| `database_file` | `/var/lib/shinken/livestatus.db` | Fichier de la base. |
| `archive_path` | dossier `archives` à côté de la base | Dossier des bases archivées, une par jour. |
| `max_logs_age` | `1y` | Durée de conservation : un nombre, puis `d` (jours), `w` (semaines), `m` (31 jours) ou `y` (années). `0` = sans limite. |
| `journal_mode` | `wal` | Mode du journal SQLite : `wal`, `delete`, `truncate`, `persist`, `memory` ou `off`. |
| `use_aggressive_sql` | `0` | 1 = traduire davantage de filtres en SQL. |
| `read_only` | `0` | 1 = lire la base sans jamais y écrire. |

## logstore\_null

Ne garde aucun historique : la table `log` de Livestatus est vide.

Fichier : `etc/modules/logstore-null.cfg`. Chargé par : livestatus.

Aucun paramètre.

## named\_pipe

Lit les commandes externes dans un tube nommé. Voir [commandes externes](../15-checks-passifs-commandes-externes.md).

Fichier : `etc/modules/named-pipe.cfg`. Chargé par : arbiter, receiver.

| Paramètre | Défaut | Effet |
|---|---|---|
| `command_file` | `/var/lib/shinken/nagios.cmd` | Chemin du tube. Le module le crée. |

## pickle\_retention\_file

Garde l'état entre deux démarrages du scheduler. Voir [rétention](../25-retention.md).

Fichier : `etc/modules/retention-pickle.cfg`. Chargé par : scheduler.

| Paramètre | Défaut | Effet |
|---|---|---|
| `path` | `/var/lib/shinken/retention.dat` | Fichier de rétention, le même pour tous les schedulers. |
| `pickle_protocol` | `2` | Format d'écriture, de 2 au plus haut que connaît Python. |

## status\_webui

Page d'état en lecture seule, `/api/status` (JSON) et `/healthz`. Voir [l'interface web](../03-interface-web.md).

Fichier : `etc/modules/status-webui.cfg`. Chargé par : broker.

| Paramètre | Défaut | Effet |
|---|---|---|
| `host` | `127.0.0.1` | Adresse d'écoute. La page n'a pas d'authentification. |
| `port` | `8080` | Port TCP. |
| `health_max_brok_age` | `300` | Secondes sans nouvelle d'un scheduler avant que `/healthz` réponde en erreur. |

## Modules d'exemple

Les modules `dummy_arbiter`, `dummy_broker`, `dummy_broker_external`, `dummy_poller`, `dummy_scheduler` servent de modèle aux développeurs : voir [écrire un module](../../dev/ecrire-un-module.md). Ne pas les charger en production.

Retour à l'[index de la référence](README.md).
