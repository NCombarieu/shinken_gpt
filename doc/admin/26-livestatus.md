# Livestatus : interroger et piloter Shinken

**Public :** administrateur de la supervision, niveau expert.

Livestatus est un protocole texte simple, issu de Nagios (MK Livestatus),
pour **lire l'état** de la supervision et **envoyer des commandes**. Thruk,
`shinken-healthcheck` et de nombreux outils l'utilisent. Il est servi par le
module `livestatus` du broker.

## Configuration

`etc/modules/livestatus.cfg` :

| Paramètre | Rôle | Défaut |
|---|---|---|
| `host` | adresse d'écoute ; `*` ou `0.0.0.0` = toutes | `127.0.0.1` |
| `port` | port TCP ; `none` = pas de TCP | aucun (`50000` dans le fichier fourni) |
| `socket` | socket Unix, en plus du port TCP | aucun |
| `socket_mode` | droits du socket Unix | `0660` |
| `allowed_hosts` | adresses et réseaux autorisés en TCP (IPv4 ou IPv6, pas de nom), séparés par des virgules ; vide = tous | vide |
| `allow_commands` | `0` refuse les commandes externes : lecture seule | `1` |
| `require_authuser` | `1` refuse les requêtes sans en-tête `AuthUser`. Pas avec Thruk, qui ne l'envoie pas : il n'afficherait plus rien | `0` |
| `service_authorization` | `strict` : un contact ne voit que ses propres services ; `loose` : aussi tous ceux des hôtes qu'il voit | `loose` |
| `group_authorization` | `strict` : un contact voit un groupe s'il en voit tous les membres ; `loose` : un seul suffit | `strict` |
| `modules` | sous-module de stockage de l'historique | `logstore-sqlite` dans le fichier fourni |
| `max_connections` | connexions simultanées ; au-delà, elles sont refusées | `200` |
| `max_request_size` | taille maximale d'une requête, en octets | `1048576` |
| `idle_timeout` | secondes avant la fermeture d'une connexion inactive | `300` |
| `max_wait_time` | durée maximale, en secondes, d'une attente (`WaitCondition`) sans `WaitTimeout` | `3600` |
| `max_regex_length` | longueur maximale d'une expression régulière | `2048` |

Après un changement, rechargez la configuration (`shinken-reload`), **puis** redémarrez le
broker. Il ne charge ses modules qu'une fois, avec les paramètres que l'arbiter lui donne : dans
l'autre ordre, il peut garder les anciens, et rien ne le dit. Livestatus répond de nouveau en une
minute environ. Pour vérifier `allow_commands 0`, voir
[envoyer une commande](#envoyer-une-commande).

### Dans les conteneurs

- L'adresse `127.0.0.1` est remplacée par `0.0.0.0` au démarrage, sinon le port
  publié ne répondrait pas. Le port est publié sur l'hôte en
  `127.0.0.1:50000` uniquement.
- Vu du broker, un client du serveur n'a pas l'adresse `127.0.0.1` mais celle
  de la passerelle du réseau Podman (`10.89.x.1` par exemple). Si vous utilisez
  `allowed_hosts`, autorisez ce réseau, **et** `127.0.0.1` pour le test de vie
  du conteneur. Un client refusé est écrit dans le journal du broker :
  `Connection attempt from illegal ip address 10.89.3.1`.
- Avec `require_authuser 1`, le test de vie du conteneur marche toujours. Pour
  l'état des hôtes, ajoutez un nom de contact :
  `shinken-healthcheck --auth-user admin`.

### Historique : `logstore-sqlite`

Les requêtes sur la table `log` (historique des alertes, notifications, et
les rapports de disponibilité de Thruk) sont servies par le sous-module
`logstore-sqlite` (`etc/modules/logstore-sqlite.cfg`) :

| Paramètre | Rôle | Valeur fournie |
|---|---|---|
| `database_file` | base SQLite | `/var/lib/shinken/livestatus.db` |
| `max_logs_age` | durée de conservation : nombre suivi de `d` (jours), `w` (semaines), `m` (mois) ou `y` (années) | `3m` |
| `archive_path` | dossier des archives | `/var/lib/shinken/archives/` |

Le sous-module `logstore-null` n'enregistre rien (pas d'historique, pas de
rapport) : utile pour un broker secondaire ou des tests. Si `logstore-sqlite`
ne peut pas être chargé, Livestatus se rabat sur `logstore-null` et le
signale dans le journal du broker.

Pendant un arrêt du broker, chaque scheduler garde les alertes et les notifications, et les
donne au broker quand il revient : l'historique n'a pas de trou. Deux limites :

- un scheduler garde 10 000 lignes de journal, ou 5 par hôte et service s'il en a plus de
  2 000. Au-delà, les plus anciennes sont perdues ;
- ces lignes sont en mémoire : un scheduler qui s'arrête les perd.

Quand le disque est plein, Livestatus répond toujours, mais l'historique de ce moment est
perdu. `brokerd.log` le dit : `The last lines of the history are lost`. L'archivage des
jours passés, à 0 h 05, attend alors le jour suivant (`Archiving failed`), sans rien perdre.

Les autres paramètres sont dans la
[référence des modules](reference/parametres-modules.md). Une base endommagée est mise
de côté sous le nom `<database_file>.corrupt-AAAAMMJJ-HHMMSS`, et une base neuve est
créée.

## Le langage (LQL)

Une requête est un bloc de lignes terminé par une **ligne vide** :

```
GET <table>
Columns: <colonne> <colonne> ...
Filter: <colonne> <opérateur> <valeur>
```

### Interroger à la main

```bash
printf 'GET hosts\nColumns: name state plugin_output\n\n' | nc -N 127.0.0.1 50000
```

`-N` ferme l'envoi quand la requête est partie. L'option dépend de la version
de `nc` installée :

| Version | Commande |
|---|---|
| `nc` d'OpenBSD (Debian, Ubuntu : paquet `netcat-openbsd`) | `nc -N` |
| `ncat` (paquet `nmap-ncat` de RHEL et Fedora, où `nc` désigne `ncat`) | `nc`, sans option |
| `netcat-traditional` | `nc -q 1` |

Livestatus ferme la connexion après chaque réponse. Pour en envoyer plusieurs
sur la même connexion, ajoutez `KeepAlive: on` à chaque requête.

### Tables principales

| Table | Contenu |
|---|---|
| `hosts` | hôtes : `name`, `address`, `state` (0 UP, 1 DOWN, 2 UNREACHABLE), `plugin_output`, `last_check`… |
| `services` | services : `host_name`, `description`, `state` (0 à 3), `state_type` (0 SOFT, 1 HARD), `acknowledged`, `acknowledgement_type` (0 aucun, 1 normal, 2 *sticky*), `scheduled_downtime_depth`, `latency`… |
| `hostgroups`, `servicegroups`, `contacts`, `contactgroups`, `commands`, `timeperiods` | objets de configuration |
| `downtimes`, `comments` | downtimes et commentaires en cours |
| `log` | historique (nécessite `logstore-sqlite`) |
| `status` | état global du moteur. `connections` et `requests` comptent les clients de Livestatus ; `forks`, `neb_callbacks`, `log_messages`, `host_checks` et `service_checks` restent à 0 |
| `schedulers`, `pollers`, `reactionners`, `brokers` | daemons et leur état (`alive`) |
| `problems` | problèmes et leurs impacts |
| `columns` | les colonnes des tables, avec leur description (sauf `schedulers`, `pollers`, `reactionners`, `brokers` et `problems`) |
| `hostsbygroup`, `servicesbygroup`, `servicesbyhostgroup` | jointures avec les groupes |

Pour connaître les colonnes d'une table :

```
GET columns
Columns: name type description
Filter: table = services
```

### Exemples

Services en problème HARD, non acquittés, hors downtime :

```
GET services
Columns: host_name description state plugin_output
Filter: state > 0
Filter: state_type = 1
Filter: acknowledged = 0
Filter: scheduled_downtime_depth = 0
```

Nombre de services par état :

```
GET services
Stats: state = 0
Stats: state = 1
Stats: state = 2
Stats: state = 3
```

Alertes des dernières 24 heures :

```
GET log
Columns: time host_name service_description state plugin_output
Filter: class = 1
Filter: time >= 1793404800
```

(remplacez l'horodatage par `$(( $(date +%s) - 86400 ))`). Mettez toujours un
filtre sur `time` : sans lui, tout l'historique est lu. Valeurs de `class` :
1 = alertes, 2 = événements du programme, 3 = notifications, 4 = résultats
passifs, 5 = commandes externes, 6 = états courants et transitions de période,
0 = le reste.

Temps d'exécution moyen et latence maximale par hôte :

```
GET services
Stats: avg execution_time
Stats: max latency
StatsGroupBy: host_name
```

(fonctions : `sum`, `min`, `max`, `avg`, `std`, `suminv`, `avginv`).

Réponse en JSON, avec les noms de colonnes :

```
GET hosts
Columns: name state
OutputFormat: json
ColumnHeaders: on
```

`OutputFormat` accepte `csv` (défaut), `json`, `python` et `wrapped_json` (les
données, les colonnes et le nombre total de lignes, utile avec `Limit:`).

### Opérateurs de filtre

`=`, `!=`, `<`, `>`, `<=`, `>=`, `~` (expression régulière), `~~`
(expression régulière insensible à la casse), `=~` (égalité insensible à la
casse). Plusieurs `Filter:` se combinent en ET ; `Or: 2` combine les deux
derniers en OU, `And: 2` en ET, `Negate:` inverse le dernier. `StatsAnd`,
`StatsOr` et `StatsNegate` font la même chose avec les `Stats:`.

Pour une colonne qui est une liste (`contacts`, `groups`, `parents`…), `>=` veut dire
« contient », `<` « ne contient pas », et `=` sans valeur « liste vide ».

Pour chercher une variable personnalisée, donnez son nom en majuscules et sans `_`, puis la
valeur. Une variable absente compte comme vide :

```
GET hosts
Columns: name
Filter: custom_variables = SITE Lyon
```

(`host_custom_variables` dans la table `services`.)

Une expression régulière est limitée à 2 048 caractères. Dans l'image, une
requête s'arrête aussi après 10 secondes de recherche. Hors conteneur, cette
seconde limite demande le paquet Python `regex`
(`python3 -m pip install regex`, dans l'environnement Python du broker) ; sans
lui, une seule expression mal choisie peut bloquer le module. Le journal du
broker le dit alors au démarrage : `The Python package 'regex' is missing`, avec
la commande à lancer.

### Particularités

- `Sort:` et `Offset:` ne sont pas pris en charge : l'en-tête est ignoré. Triez
  du côté du client.
- `Limit: 0` ne renvoie aucune ligne. Pour les avoir toutes, n'envoyez pas `Limit:`.
- Une colonne inconnue dans `Columns:` donne une valeur vide, sans erreur : des clients
  comme Multisite en demandent, et ont besoin des autres colonnes.
- En JSON, `custom_variables` est une liste de paires `["SITE", "Lyon"]` ; d'autres moteurs
  donnent un objet. `custom_variable_names` et `custom_variable_values` sont les mêmes partout.
- Une attente (`WaitCondition`) sans `WaitTimeout` s'arrête, sans réponse, dès
  que le client ferme son envoi, ce que fait `nc -N`. Ajoutez
  `WaitTimeout: <millisecondes>`.
- `next_check` vaut 0 quand aucun check n'est prévu (checks actifs désactivés,
  période sans heure valide).
- `staleness` est l'âge du dernier résultat, en nombre de `check_interval` (en minutes si
  `check_interval` vaut 0) : au-dessus de 1, l'hôte ou le service est en retard.
- Quand un scheduler est mort et que personne ne le remplace, ses hôtes et services
  restent dans les réponses, avec leur dernier état. `GET schedulers` donne `alive` à 0
  pour lui, et le `last_check` des objets ne change plus.
- Si le module s'arrête par erreur, le broker le relance. Il redemande ses données aux
  schedulers : pendant une quinzaine de secondes, les tables sont vides, sans erreur.

### Erreurs

Sans `ResponseHeader`, une erreur est renvoyée comme du texte à la place des
données. Dans un script, demandez l'en-tête `ResponseHeader: fixed16` : la
première ligne donne alors un code et la longueur de la réponse.

| Code | Cause |
|---|---|
| 200 | réponse correcte |
| 403 | commande refusée (`allow_commands 0`) ou `AuthUser` absent |
| 404 | table inconnue |
| 450 | colonne inconnue dans `Filter` ou `Stats` |
| 452 | requête mal formée : opérateur, expression régulière, format… |
| 500 | erreur interne, à signaler |

### Restreindre à un utilisateur

`AuthUser: <contact_name>` limite la réponse aux objets dont ce contact est
destinataire. La limite s'applique aux hôtes, services, groupes, commentaires,
downtimes et à l'historique, **pas** aux contacts, commandes et périodes.
`service_authorization` et `group_authorization` n'agissent que sur ces requêtes.

`AuthUser` est écrit par le client : ce n'est pas une authentification. NagVis
l'envoie avec `only_permitted_objects=1`. Thruk 3 ne l'envoie jamais : il filtre
lui-même, avec `Filter: contacts >= <login>` (voir
[comptes et droits](../thruk/03-comptes-et-droits.md#2-visibilité--le-login-doit-être-un-contact-shinken)).

## NagVis

[NagVis](https://www.nagvis.org/) affiche l'état des hôtes et des services sur des cartes.
Son backend `mklivestatus` lit Shinken. Utilisez le paquet `nagvis` de Debian 13 : celui de
Debian 12 (1.9.34) ne marche pas avec le PHP 8.2 de Debian 12, chaque page affiche `Creation of
dynamic property GlobalMainCfg::$PUCACHE is deprecated`.

La section du backend existe déjà dans `/etc/nagvis/nagvis.ini.php`. Remplacez sa ligne
`socket=`, qui donne le socket d'Icinga :

```ini
[backend_live_1]
backendtype="mklivestatus"
socket="tcp:127.0.0.1:50000"
```

Pour un socket Unix du module : `socket="unix:/chemin/du/socket"`. Dans un conteneur du
réseau de Shinken : `tcp:broker:50000`.

Essayé avec NagVis 1.9.47 : hôtes, services, groupes d'hôtes et de services, groupes
dynamiques, carte des parents (`sources=automap`), acquittements, downtimes, états HARD
seuls. NagVis pâlit un objet dont la colonne `staleness` dépasse 1,5
(`staleness_threshold`) : c'est normal pour un service passif qui ne reçoit rien.

## Envoyer une commande

```
COMMAND [<horodatage>] <NOM>;<arguments>
```

Une commande n'a pas de réponse. Pour savoir si Livestatus l'a acceptée,
ajoutez la ligne `ResponseHeader: fixed16` : code 200, ou 403 si
`allow_commands` vaut 0. Cela ne dit pas si la commande a eu un effet : voir
[vérifier qu'une commande est arrivée](15-checks-passifs-commandes-externes.md#vérifier-quune-commande-est-arrivée)
et la [liste des commandes](reference/commandes-externes.md). Un essai sans effet, car cet hôte
n'existe pas :

```bash
printf 'COMMAND [%s] ADD_HOST_COMMENT;hote-inconnu;0;essai;essai\nResponseHeader: fixed16\n\n' \
    "$(date +%s)" | nc -N 127.0.0.1 50000
```

Chaque commande est écrite dans le journal du broker
(`/var/log/shinken/brokerd.log`) avec l'adresse du client et son `AuthUser`, `none` s'il
n'en donne pas. C'est le cas de Thruk, qui écrit l'auteur dans son propre `thruk.log`.

> **Attention** — Livestatus n'a pas d'authentification : tout client qui
> joint le port peut lire toute la supervision et envoyer n'importe quelle
> commande. Ne publiez jamais le port 50000 hors de la machine ; pour un
> accès distant, passez par un tunnel SSH. Voir
> [sécurité](../exploitation/09-securite.md).
