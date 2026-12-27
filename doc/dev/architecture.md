# Architecture du code

**Public :** développeur. Description de l'architecture **réelle** de cette
version ; les noms de fichiers sont relatifs à la racine du dépôt.

## Vue d'ensemble

Six processus (daemons) indépendants, qui communiquent en HTTP. Chacun est
lancé par un script `bin/shinken-<daemon>` qui instancie une classe de
`shinken/daemons/` :

| Daemon | Classe | Fichier | Port |
|---|---|---|---|
| arbiter | `Arbiter` | `shinken/daemons/arbiterdaemon.py` | 7770 |
| scheduler | `Shinken` | `shinken/daemons/schedulerdaemon.py` (+ `shinken/scheduler.py`) | 7768 |
| poller | `Poller` | `shinken/daemons/pollerdaemon.py` (+ `shinken/satellite.py`) | 7771 |
| reactionner | `Reactionner` | `shinken/daemons/reactionnerdaemon.py` (+ `shinken/satellite.py`) | 7769 |
| broker | `Broker` | `shinken/daemons/brokerdaemon.py` | 7772 |
| receiver | `Receiver` | `shinken/daemons/receiverdaemon.py` | 7773 |

Base commune :

- `shinken/daemon.py` (`Daemon`) : lecture du `.ini`, fichier PID, journal
  local, serveur HTTP, modules, signaux, boucle principale ;
- `shinken/satellite.py` (`BaseSatellite`, `Satellite`) : réception de la
  configuration, files d'actions, workers.

Autres programmes de `bin/` :

| Programme | Rôle |
|---|---|
| `shinken` | commandes d'administration (`cli/`) |
| `shinken-secret` | crée le secret partagé, vérifie celui d'une machine |
| `shinken-reload` | vérifie la configuration, puis redémarre l'arbiter |
| `shinken-healthcheck` | test de santé d'un daemon, sans dépendance |
| `shinken-discovery` | outil de découverte |

Dans un daemon, la boucle principale et le serveur HTTP tournent dans des
threads différents. Une route attend que la boucle principale rende le
verrou, à la fin du tour en cours, sauf si sa méthode porte `need_lock = False`.

## Flux de la configuration

```
etc/*.cfg ──► Arbiter
               │ Config.read_config()       shinken/objects/config.py : lecture, cfg_dir, macros de ressource
               │ create_objects()           un objet Python par « define »
               │ linkify_templates(), apply_inheritance(), explode(),
               │ fill_default(), linkify(), is_correct()
               │ cut_into_parts()           une part par scheduler, sans séparer les hôtes liés
               ▼
           Dispatcher (shinken/dispatcher.py)
               │ POST /put_conf             une part de configuration par scheduler
               │ POST /put_conf             aux satellites : la liste des schedulers à contacter
               ▼
  scheduler(s)     poller(s), reactionner(s), broker(s), receiver(s)
```

L'arbiter interroge ensuite régulièrement chaque daemon (`GET /ping`,
`/what_i_managed`). Si un daemon meurt, il donne sa part à un daemon de secours.

La configuration n'est lue qu'au démarrage de l'arbiter : il n'y a pas de
rechargement à chaud. `shinken-reload` redémarre donc l'arbiter ; les autres
daemons continuent de tourner et reçoivent la nouvelle configuration.

Les objets de configuration sont dans `shinken/objects/` : une classe par
type (`Host`, `Service`, `Contact`, `Timeperiod`…) et une classe conteneur
(`Hosts`, `Services`…).

- `properties` décrit les directives acceptées (types dans
  `shinken/property.py`). La [référence](../admin/reference/README.md) est
  générée à partir de là : voir [documenter](../../DEVELOPMENT.md#documenter).
- `running_properties` décrit l'état pendant l'exécution.
- Dans les deux, `fill_brok` dit quels broks portent la valeur, et
  `retention=True` la fait garder par la rétention.

## Flux des checks

```
Scheduler                                    Poller
  Scheduler.schedule()  crée des Check        │
  (shinken/check.py)                          │ GET /get_checks (poller_tags, worker_capable…)
        ◄─────────────────────────────────────┤
                                              │ Worker (shinken/worker.py) exécute la commande
                                              │ (shinken/action.py : sous-processus, timeout)
        ◄─────────────────────────────────────┤ POST /put_results
  consume_results()  → SchedulingItem.consume_result()
     (shinken/objects/schedulingitem.py) : SOFT/HARD, flapping,
     notifications, event handlers, dépendances
```

Le poller **tire** le travail (`polling_interval`). Un poller déclaré
`passive 1` est au contraire alimenté par le scheduler (`/push_actions`,
`/get_returns`).

Le poller garde `max_workers` processus ouverts. Chacun mène jusqu'à
`processes_by_worker` commandes à la fois. Un worker qui meurt est remplacé. Un
autre relance son check, une seule fois. Une notification ou un event handler n'est
pas relancé : il a peut-être déjà eu lieu, et revient en erreur au scheduler. Un
check ou une action dont le résultat ne revient pas, parce que le daemon a disparu,
est relancé après `time_to_orphanage` secondes : voir
[ce choix](decisions.md#quand-le-résultat-dune-action-est-perdu).

Le reactionner fonctionne de même pour les `Notification`
(`shinken/notification.py`) et `EventHandler` (`shinken/eventhandler.py`) :
`/get_checks` avec `do_actions=True`.

Les macros des lignes de commande sont résolues **par le scheduler** avant
l'envoi (`shinken/macroresolver.py`) : le poller exécute une ligne finale.

## Flux des broks (diffusion de l'état)

Un **brok** (`shinken/brok.py`) est un message d'état : configuration
initiale d'un objet, résultat de check, changement d'état, journal…

```
scheduler / poller / reactionner / receiver ──► (file de broks)
                                   ◄── GET /get_broks ── Broker
arbiter ── POST /push_broks ──► Broker
Broker ──► modules : manage_brok(brok)  (livestatus, status_webui, …)
```

Le broker tire les broks des autres daemons ; l'arbiter lui pousse les
siens. À chaque tour de boucle il demande d'abord aux schedulers, puis aux pollers, aux
reactionners et aux receivers, pendant une seconde au plus. Un daemon muet lui coûte
3 secondes : un seul par tour, et de moins en moins souvent (de 10 secondes à 1 minute).

Chaque module du broker reçoit chaque brok (`BaseModule.manage_brok` appelle
`manage_<type>_brok`).

## Flux des commandes externes

```
Livestatus (module du broker) / nagios.cmd (module named-pipe du receiver)
     │ ExternalCommand
     ▼
Broker, Receiver  ◄── GET /get_external_commands ── Arbiter  ◄── nagios.cmd (module named-pipe de l'arbiter)
     │
Arbiter : ExternalCommandManager (mode « dispatcher », shinken/external_command.py)
     │  commande interne (RESTART_PROGRAM…) : exécutée par l'arbiter
     │  commande sur un hôte ou un service : envoyée au scheduler qui le gère
     │  autre commande : envoyée à tous les schedulers
     ▼
Scheduler : POST /run_external_commands → ExternalCommandManager (mode « applyer »)
```

- L'arbiter garde les commandes qu'il n'a pas pu envoyer. Il les renvoie avec le
  même `batch_id` : le scheduler n'exécute un lot qu'une fois.
- Avec `direct_routing=1`, le receiver envoie lui-même aux schedulers les
  commandes qui nomment un hôte ou un service (mode « receiver »), avec un
  `batch_id` lui aussi.
- La méthode qui applique une commande porte son nom
  (`ExternalCommandManager.PROCESS_HOST_CHECK_RESULT`), avec ses arguments.

## Modules

Un module est un paquet Python de `modules/`, chargé par
`shinken/modulesmanager.py` dans un daemon dont la directive `modules` le nomme.
Il est **interne** (appelé dans le processus du daemon) ou **externe**
(processus séparé, échanges par files). Voir
[écrire un module](ecrire-un-module.md).

| Module | Daemon | Rôle |
|---|---|---|
| `livestatus` | broker | serveur Livestatus (TCP 50000) |
| `logstore_sqlite`, `logstore_null` | broker (sous-modules de livestatus) | historique `GET log` |
| `status_webui` | broker | page d'état et API JSON |
| `retention_pickle` | scheduler | sauvegarde et restauration de l'état |
| `named_pipe` | arbiter, receiver | tube `nagios.cmd` |
| `dummy_*` | — | exemples et tests |

## Couche réseau

- Serveur : `shinken/http_daemon.py` — Bottle sur **Cheroot**, un pool de
  threads (`daemon_thread_pool_size`), TLS optionnel. `shinken/http_server.py`
  empêche un client sans secret d'occuper ces threads. Chaque méthode publique
  des objets « interface » (`Interface`, `IForArbiter`, `IChecks`, `IBroks`…)
  devient une route `/<nom>` (et `/<nom-avec-tirets>`).
- Client : `shinken/http_client.py` — **pycurl**, connexions persistantes.
- Secret partagé : chaque requête porte l'en-tête `X-Shinken-Token`
  (`shinken/misc/sharedsecret.py`). Sans lui, le daemon répond 401, sauf sur
  les adresses du test de santé (`HTTPDaemon.PUBLIC_ENDPOINTS`).
- Sérialisation : pickle, compressé et encodé, avec désérialisation
  restreinte (`shinken/safepickle.py`). Détails :
  [protocole entre daemons](protocole-inter-daemons.md).

## Se surveiller soi-même

| Route ou programme | Ce qu'il dit |
|---|---|
| `/ping` | le serveur HTTP répond, même si la boucle principale est bloquée |
| `/main_loop_age` | secondes depuis le dernier tour de la boucle principale |
| `/secret_problem` | ce qui ne va pas avec le secret partagé de ce daemon |
| `/get_stats_struct` | version, état des modules, métriques internes |
| `shinken-healthcheck` | combine les trois premières ; utilisé par l'image |
| `shinken/stats.py` | envoie les métriques internes à StatsD |

## Autres composants

| Fichier | Rôle |
|---|---|
| `shinken/log.py`, `shinken/structured_logging.py`, `shinken/bin_utils.py` | journalisation (voir [journalisation](journalisation.md)) |
| `shinken/daterange.py`, `shinken/objects/timeperiod.py` | périodes de temps |
| `shinken/dependencynode.py` | business rules (`bp_rule`) |
| `shinken/downtime.py`, `shinken/acknowledge.py`, `shinken/comment.py` | downtimes, acquittements, commentaires |
| `shinken/trigger_functions.py`, `shinken/objects/trigger.py` | triggers : code Python lancé par le scheduler après un résultat |
| `shinken/discovery/` | outil de découverte, peu couvert par les tests |
| `shinken/misc/regenerator.py`, `shinken/misc/datamanager.py` | reconstruit l'état de la supervision à partir des broks, pour les modules du broker |
| `shinken/misc/reloadwatch.py` | dit aux modules du broker, pendant un rechargement, quand un hôte est vraiment supprimé |
| `containers/entrypoint.sh` | point d'entrée de l'image |

## Pour commencer à lire le code

1. `shinken/objects/item.py` puis `host.py` / `service.py` : modèle objet.
2. `shinken/objects/schedulingitem.py` : `consume_result`, la logique
   d'état (SOFT/HARD, notifications).
3. `shinken/scheduler.py` : la boucle du scheduler (`run`, tâches
   récurrentes).
4. `shinken/satellite.py` et `shinken/worker.py` : exécution des actions.
5. `shinken/dispatcher.py` : répartition de la configuration.
