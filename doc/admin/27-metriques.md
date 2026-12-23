# Métriques et graphiques

**Public :** administrateur de la supervision, niveau expert.

Deux sortes de métriques sont à distinguer.

## 1. Les données de performance des checks (perfdata)

Ce sont les mesures renvoyées par les plugins après le `|`
(`'temps'=0.12s;1;3;0;`, voir [écrire un plugin](16-ecrire-un-plugin.md)).
Shinken les transmet au broker avec chaque résultat
(`process_perf_data 1`, actif dans les modèles fournis).

**État dans cette version :**

- elles sont visibles dans Thruk (*Performance Data*) et interrogeables par
  Livestatus (colonne `perf_data`) ;
- **aucun module n'exporte l'historique des perfdata** vers une base de
  séries temporelles (Graphite, InfluxDB…). Les modules historiques de
  Shinken pour cela (`graphite`, `influxdb`) n'ont pas été portés en
  Python 3 ;
- le profil `experimental-metrics` de `compose.yaml` démarre InfluxDB et
  Grafana mais **rien ne les alimente** : c'est un chantier, pas une
  fonction disponible. Ses identifiants par défaut sont des exemples.

**Solutions possibles aujourd'hui :**

| Solution | Principe |
|---|---|
| Interrogation périodique de Livestatus | un script lit `GET services` / `Columns: host_name description perf_data last_check` toutes les minutes et écrit les valeurs dans votre base de séries temporelles. |
| Thruk + greffon de graphiques | certaines distributions de Thruk intègrent un grapheur alimenté par les perfdata ; il faut alors lui fournir les données par l'une des méthodes ci-dessus. |
| Module broker | un module Python (voir [écrire un module](../dev/ecrire-un-module.md)) qui reçoit les broks `service_check_result` et écrit dans la base. C'est la solution propre, à développer. |

## 2. Les métriques internes de Shinken

Le fonctionnement des daemons eux-mêmes (files d'attente, temps de
traitement, nombre d'objets) peut être envoyé à un serveur **StatsD**
(UDP). Changez ces lignes de `etc/shinken.cfg`, puis lancez `shinken-reload` :

```
statsd_enabled=1
statsd_host=statsd.example.com
statsd_port=8125
```

L'arbiter transmet le réglage à tous les daemons, et chacun envoie ses propres
métriques : **chaque** machine doit joindre le serveur StatsD.

| Option | Rôle | Valeur fournie |
|---|---|---|
| `statsd_interval` | secondes entre deux envois des tailles de files, de la latence et du nombre d'objets | 10 |
| `statsd_pattern` | forme du nom. `{name}` : nom du daemon, `{service}` : son type, `{metric}` : la métrique | `shinken.{name}.{metric}` |
| `statsd_prefix` | utilisé seulement si `statsd_pattern` est **absent** : le nom est alors `préfixe.métrique`, sans le nom du daemon | `shinken` |
| `statsd_types` | familles envoyées : `system` (mémoire, processus), `queue` (files, latence), `object` (nombre d'objets), `perf` (durées) | les quatre |

Avec deux daemons du même type, gardez `{name}` dans `statsd_pattern`, sinon leurs
métriques se mélangent.

### Les métriques à suivre

| Métrique (après `shinken.scheduler-master.`) | Ce qu'elle dit |
|---|---|
| `core.scheduler.latency.avg` et `.max` | retard des checks, en secondes : elle doit rester stable (les 5 % extrêmes sont écartés) |
| `core.scheduler.checks.scheduled`, `.inpoller` | checks en attente, et checks confiés à un poller |
| `scheduler.checks.reenabled`, `scheduler.actions.reenabled` | checks et notifications donnés à un daemon qui n'a pas répondu, puis relancés |
| `scheduler.checks.dropped`, `scheduler.broks.dropped`, `scheduler.actions.dropped` | files pleines, données jetées. Doit rester à zéro |
| `core.scheduler.mem` | mémoire maximale prise par le processus, en octets |

| Métrique du poller (après `shinken.poller-master.`) | Ce qu'elle dit |
|---|---|
| `core.poller.actions.queue` | checks reçus qui attendent un processus libre. Au-dessus de zéro en permanence : le poller est débordé |
| `core.poller.actions.in` | checks reçus |

Les temps des requêtes entre daemons s'appellent `http.<fonction>.<étape>`, ceux des
étapes du scheduler `loop.scheduler.<étape>`.

### Vérifier que ça arrive

Sur le serveur StatsD, arrêtez-le un instant et écoutez à sa place :

```bash
nc -u -l 8125
```

Des lignes comme `shinken.arbiter-master.core.arbiter.hosts:2|g` doivent arriver en
quelques secondes. Sinon, cherchez `Cannot send the metrics to the statsd server` dans les
journaux. UDP ne signale pas les autres problèmes : regardez le pare-feu. Si le nom
du serveur ne se résout pas, les daemons réessaient toutes les minutes.

Les anciennes options `api_key`, `secret` et `http_proxy` (service Kernel) n'ont plus
d'effet.

Ces métriques servent à surveiller la santé de Shinken (voir
[surveiller Shinken](../exploitation/07-surveiller-shinken.md) et
[performances](24-performances.md)), pas l'état des hôtes supervisés.
