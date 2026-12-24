# Protocole entre daemons

**Public :** développeur.

Les six daemons se parlent en HTTP. Qui se connecte à qui, et comment créer et copier
le secret : [sécurité](../exploitation/09-securite.md). Cette page décrit les requêtes.

## Transport

- **HTTP/1.1** sur les ports des daemons (7768 à 7773 par défaut, directive
  `port` des `.ini` et des définitions de daemons).
- Serveur : Bottle (`shinken/http_daemon.py`) sur Cheroot, que `shinken/http_server.py`
  adapte à un port ouvert à tous. La directive `http_backend` est conservée pour
  compatibilité mais ignorée.
- Client : pycurl (`shinken/http_client.py`), connexions persistantes, délais
  `timeout` (test de vie, 3 s par défaut) et `data_timeout` (données, 120 s). Il ne suit
  aucune redirection et ignore les variables `http_proxy`, `https_proxy` et `all_proxy`.
- TLS en option (`use_ssl`), 1.2 au minimum. Le client vérifie que le certificat vient de
  `ca_cert`, et, avec `hard_ssl_name_check`, qu'il porte l'adresse appelée. Il ne présente
  pas de certificat : c'est le secret qui l'authentifie.

## Authentification

Chaque requête porte l'en-tête `X-Shinken-Token`, avec le secret partagé par tous les
daemons. Le serveur le compare avant de lire les arguments (`HTTPDaemon.authenticate`).

- Quatre adresses se passent du secret : `/`, `/ping`, `/main_loop_age` et
  `/secret_problem`. Elles ne changent rien, et ne donnent que `OK`, `pong`, un nombre de
  secondes, et une phrase si ce daemon n'a pas de secret, ou un ancien.
- Ce que répond `/secret_problem` ne dépend jamais des requêtes reçues : un inconnu, ou une
  machine retirée, rendrait le daemon `unhealthy`. L'arbiter y ajoute le nombre de daemons
  qui refusent son secret depuis 5 minutes : il le sait par ses propres requêtes.
- Un secret absent ou faux donne 401, et une ligne par minute dans le journal du serveur.
- `/ping` répond à tout le monde : après lui, l'arbiter demande `/get_running_id`, pour
  savoir si le daemon accepte aussi ses ordres.
- Un daemon sans secret refuse tout le reste, sauf avec `http_allow_unauthenticated=1`.

Une nouvelle route est protégée d'office. N'ajoutez un nom à
`HTTPDaemon.PUBLIC_ENDPOINTS` que si sa réponse peut être lue par n'importe qui.

Essai à la main :

```bash
podman-compose exec scheduler python3 -c '
import urllib.request
secret = open("/var/lib/shinken/shared_secret").read().strip()
request = urllib.request.Request("http://localhost:7768/get_stats_struct",
                                 headers={"X-Shinken-Token": secret})
print(urllib.request.urlopen(request).read().decode())'
```

### Un client sans secret

Il ne doit ni occuper un thread, ni remplir la mémoire (`shinken/http_server.py`) :

- la négociation TLS, la première ligne et les en-têtes arrivent sans occuper de
  thread. Le client a 10 secondes pour les envoyer ;
- le corps n'est lu qu'après le contrôle du secret. Sinon la réponse part, et la suite est
  jetée, pendant 10 secondes au plus ;
- la connexion est fermée après une réponse. Seul un client qui a montré le secret la
  garde ;
- un corps envoyé en morceaux (`Transfer-Encoding: chunked`) est toujours refusé.

`test/test_http_strangers.py` vérifie ces règles. Une nouvelle route publique ne doit donc
pas lire de corps, ni envoyer une longue réponse.

## Routes

`HTTPDaemon.register(obj)` publie chaque méthode publique de l'objet interface sous
`/<nom>` et `/<nom-avec-tirets>` (`/get_checks` et `/get-checks`). L'attribut `method` de
la méthode donne le verbe : `get` par défaut, `post` pour les envois de données. Une
méthode dont le nom commence par `_` n'est pas publiée.

« Satellites » veut dire ici poller, reactionner, broker et receiver.

### Sur les six daemons

| Route | Verbe | Rôle |
|---|---|---|
| `/ping` | GET | test de vie |
| `/main_loop_age` | GET | secondes depuis le dernier tour de la boucle principale |
| `/secret_problem` | GET | vide, ou ce qui ne va pas avec le secret partagé de ce daemon |
| `/get_running_id`, `/get_start_time` | GET | détecter un redémarrage |
| `/get_stats_struct` | GET | état du daemon : modules, files d'attente, nombre d'objets |
| `/get_log_level`, `/set_log_level?loglevel=` | GET | niveau du journal du processus principal, jusqu'au redémarrage |
| `/profiling_data` | GET | mesures de performance |
| `/put_conf` | POST | recevoir une configuration ; le maître l'envoie aussi à l'arbiter de secours |
| `/have_conf`, `/wait_new_conf`, `/what_i_managed` | GET | suivi de la répartition par l'arbiter |
| `/api`, `/api_full` | GET | liste des routes de ce daemon, et de leurs arguments |

### Appelées par l'arbiter

| Route | Verbe | Servie par | Rôle |
|---|---|---|---|
| `/got_conf` | GET | scheduler, satellites | une configuration est-elle arrivée ? |
| `/remove_from_conf?sched_id=` | GET | satellites | ne plus servir cette configuration ; le broker oublie aussi ses objets ; un poller ou un reactionner donne encore les résultats des commandes en cours |
| `/scheduler_is_down?sched_id=` | GET | broker | aucun scheduler ne peut prendre cette configuration : garder le dernier état de ses objets |
| `/push_broks` | POST | broker | broks de l'arbiter. Chaque minute, et après un `/put_conf`, il y a l'état de tous les daemons, précédé de leurs noms (`daemon_names`) : un module oublie les autres. |
| `/get_external_commands` | GET | scheduler, satellites | commandes externes reçues par ce daemon |
| `/run_external_commands` | POST | scheduler | commandes à appliquer (`cmds`, `batch_id`, `push_flavor`) |
| `/push_host_names` | POST | receiver | hôtes de chaque scheduler, pour `direct_routing` ; renvoyés après chaque `/put_conf` |
| `/do_not_run` | GET | arbiter de secours | « je dirige, attends », à chaque tour de boucle du maître. Tant que des hôtes n'ont pas de scheduler, chaque appel ouvre une nouvelle connexion : celle qui est ouverte continue malgré un DNS en panne ou une nouvelle règle de pare-feu |
| `/is_leading` | GET | arbiter maître | demandée par l'arbiter de secours avant de prendre la main : le maître travaille-t-il encore, et chaque configuration qui a des hôtes a-t-elle un scheduler qui lui répond ? S'il manque un scheduler, le maître essaie `/do_not_run` avant de répondre non : le secours attend s'il l'a reçu. La réponse n'attend pas la fin du tour de boucle |

`sched_id` est le numéro de la configuration, pas le rang du scheduler.

`batch_id` évite d'appliquer deux fois un lot dont la réponse s'est perdue : le scheduler
retient les 1 000 derniers. L'arbiter et les receivers en envoient. Les conséquences sont dans
[haute disponibilité](../exploitation/15-haute-disponibilite.md#commandes-externes--ce-qui-est-garanti).

### Travail et données

| Route | Verbe | Servie par | Appelée par | Rôle |
|---|---|---|---|---|
| `/get_checks` | GET | scheduler | poller, reactionner | travail à faire |
| `/put_results` | POST | scheduler | poller, reactionner | résultats |
| `/push_actions`, `/get_returns` | POST, GET | poller et reactionner passifs | scheduler | mode passif (voir `push_flavor` ci-dessous) |
| `/fill_initial_broks` | GET | scheduler | broker | demander l'état complet. Il remplace les broks en attente, sauf les lignes de journal (`log`), qui ne sont nulle part ailleurs |
| `/get_broks` | GET | scheduler, poller, reactionner, receiver | broker | broks en attente |

En mode passif, le scheduler envoie aussi `push_flavor` : le numéro que l'arbiter a donné à
cette répartition. Un scheduler bloqué puis réveillé, ou retiré de la configuration, a le
même `sched_id` que son remplaçant. Le satellite ne lui prend rien et ne lui donne rien.

Un receiver envoie aussi `push_flavor` avec `/run_external_commands` : il a choisi le scheduler
avec les hôtes de cette configuration. Pendant un rechargement, les schedulers ont la nouvelle
avant les receivers. Un scheduler qui en a une autre refuse donc les commandes (503), et le
receiver les remet à l'arbiter. Un scheduler plus ancien ignore cet argument.

Ce numéro dit aussi pour quel scheduler la configuration a été faite : `push_flavor >> 32` est
le CRC-32 du nom de ce scheduler, ou 0 si l'arbiter est plus ancien. Chaque daemon rend le
numéro dans `/what_i_managed`. Un arbiter qui démarre voit donc qui a les états de quels hôtes.
Le `sched_id` ne suffit pas : c'est un rang parmi tous les realms, et il change quand un
scheduler est ajouté ou retiré.

### Pour les outils

| Route | Servie par | Rôle |
|---|---|---|
| `/get_raw_stats` | scheduler, satellites | compteurs internes |
| `/get_satellite_list`, `/get_all_states` | arbiter | daemons déclarés, et leur état |
| `/get_objects_properties?table=` | arbiter | objets de la configuration : `hosts`, `services`, `contacts`, `commands`, `hostgroups`, `servicegroups`. Sans les mots de passe des contacts ; les variables personnalisées dont le nom contient PASS, SECRET, TOKEN, KEY ou COMMUNITY sont remplacées par `********` |

## Sérialisation

| Sens | Format |
|---|---|
| arguments d'un `POST` | formulaire multipart, un champ par argument : `base64(zlib(pickle(valeur)))` |
| arguments d'un `GET` | dans l'adresse : ce sont donc des textes |
| réponses de `get_checks` et `get_broks` | `base64(zlib(pickle(objet)))`, en `application/octet-stream` |
| réponses de `get_returns` et `get_external_commands` | `pickle(objet)`, en `application/octet-stream` |
| autres réponses | JSON |

La configuration d'un `put_conf` contient elle-même des parties déjà en pickle
(protocole 4) : elles ne sont pas refaites pour chaque daemon.

Côté réception, la désérialisation passe toujours par
`SafeUnpickler.loads()` (`shinken/safepickle.py`), qui n'accepte qu'une liste
de classes autorisées : les objets Shinken attendus et quelques types de la
bibliothèque standard. Les noms de modules Python 2 présents dans d'anciens
flux (`copy_reg`, `__builtin__`) sont traduits.

> **Attention** — N'utilisez jamais `pickle.loads` directement sur une
> donnée reçue du réseau : un pickle forgé exécute du code. Toute nouvelle
> route qui reçoit des objets doit passer par `SafeUnpickler`, et toute
> nouvelle classe transmise doit être ajoutée explicitement à la liste
> blanche.

## Limites et erreurs

| Limite | Valeur | Constante |
|---|---|---|
| première ligne et en-têtes d'une requête | 64 Kio | `MAX_HEAD_SIZE` (`shinken/http_server.py`) |
| connexions en attente, sans bon secret reçu | 200, la plus ancienne est alors fermée | `MAX_WAITING_CONNECTIONS` |
| corps d'une requête | 1 Gio | `MAX_REQUEST_SIZE` (`shinken/http_daemon.py`) |
| un argument décompressé | 4 Gio | `MAX_ARGUMENT_SIZE` |

| Code | Réponse | Cause |
|---|---|---|
| 400 | `Missing argument X`, `Invalid argument X` | argument absent, illisible, trop gros, ou qui contient une classe non autorisée |
| 401 | `Shared secret required` | secret absent ou faux |
| 403 | `This table is not available` | `get_objects_properties` sur une autre table |
| 404, 405 | | route inconnue, mauvais verbe |
| 411 | `The size of the body is needed` | corps envoyé en morceaux |
| 413 | `Request too large` | corps au-delà de la limite |
| 413, 414 | | en-têtes ou première ligne au-delà de la limite |
| 500 | `Internal Server Error, see the log of the daemon` | défaut du programme : la trace est dans le journal du daemon, pas dans la réponse |
| 503 | `No configuration is loaded, send the commands later` | `run_external_commands` sur un scheduler sans configuration |
| 503 | `I have another configuration, send the commands to the arbiter` | `run_external_commands` d'un receiver, avec le `push_flavor` d'une autre configuration |
| 503 | `I am stopping, or I do not know this scheduler`, `I have no worker for these actions` | `push_actions` sur un satellite qui s'arrête, qui vient de démarrer, ou de secours. Le scheduler garde les actions, et réessaie après 5 secondes. |

Côté client, tout échec lève `HTTPException`. `HTTPNobodyThere` (nom inconnu ou
connexion refusée) permet à l'arbiter de réessayer aussitôt, et `HTTPAbandoned` dit que
le daemon appelant s'arrête.

## Incompatibilité avec Shinken 2.4

Shinken 2.4 (Python 2) envoie ses données en `PUT` avec un corps
`zlib(pickle)` au format Python 2, et sans secret. Les deux versions ne peuvent pas
dialoguer : une installation se migre en remplaçant **tous** les daemons en
même temps (voir le [guide de migration](../migration-depuis-shinken-master.md)).
