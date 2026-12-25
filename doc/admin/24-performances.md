# Performances et dimensionnement

**Public :** administrateur de la supervision et exploitant, niveau expert.

## Estimer la charge

La charge principale est le nombre de **checks par seconde** :

```
checks/s ≈ Σ (1 / (check_interval × 60))   sur tous les hôtes et services
```

Exemple : 2 000 services vérifiés toutes les 5 minutes et 200 hôtes toutes
les 5 minutes : 2 200 / 300 ≈ 7,3 checks par seconde. Ajoutez la durée
moyenne d'un check : avec 2 s par check, environ 15 checks tournent en
permanence en parallèle.

Les leviers, du plus efficace au moins efficace :

1. **Intervalles adaptés** : un certificat se vérifie une fois par jour, un
   disque toutes les 15 minutes ; seul ce qui change vite mérite 1 minute.
   Modèles prêts à l'emploi : `etc/templates/time_templates.cfg`.
2. **Checks rapides** : un délai interne court dans les plugins, des
   timeouts réalistes (`service_check_timeout`).
3. **Plus de workers** dans le poller, puis **plus de pollers**.
4. Plusieurs schedulers (voir [architecture distribuée](20-architecture-distribuee.md)).

## Réglages du poller

Dans la définition du poller (`etc/pollers/poller-master.cfg`) :

| Directive | Rôle | Valeur fournie |
|---|---|---|
| `max_workers` | nombre de processus d'exécution ; `0` = un par processeur de la machine. Tous sont lancés au démarrage : `min_workers` n'a pas d'effet | 0 |
| `processes_by_worker` | checks exécutés en parallèle par processus | 256 |
| `polling_interval` | secondes entre deux demandes de travail au scheduler | 1 |

Le plus souvent, ces valeurs suffisent : c'est la mémoire et le processeur que
prennent les **plugins** qui limitent la machine. Baissez `processes_by_worker` si
elle ne supporte pas autant de checks en même temps. Dans un conteneur limité en
processeurs, fixez `max_workers` : `0` compte ceux de la machine hôte.

Le reactionner a les mêmes directives pour les notifications et event
handlers.

> **Note** — La directive Nagios `max_concurrent_checks` est **ignorée** par
> Shinken : la concurrence se règle par le nombre de workers et de pollers.

## Réglages globaux utiles (`shinken.cfg`)

| Directive | Effet sur les performances |
|---|---|
| `max_service_check_spread`, `max_host_check_spread` | étalement des premiers checks des nouveaux objets, et des checks en retard après un arrêt (minutes) : évite un pic |
| `enable_environment_macros=0` | ne pas exporter toutes les macros en variables d'environnement (coûteux) |
| `max_plugins_output_length` | taille maximale conservée de la sortie d'un plugin (65 536 caractères dans le fichier fourni) : elle circule entre tous les daemons |
| `interval_length` | durée en secondes d'une unité d'intervalle (60) : ne pas modifier |

## Mesures de référence

1 000 hôtes et 10 000 services, les réglages fournis, tous les daemons sur une machine de
4 cœurs virtuels (partagée avec d'autres travaux). « Cœurs » : temps de processeur par
seconde, plugins compris.

| Plugin | Intervalle | Checks de service par seconde : faits / prévus | Latence moyenne | Cœurs, au total | dont poller |
|---|---|---|---|---|---|
| `/bin/true` | 5 min | 33 / 33 | 1,9 s | 0,4 | 0,07 |
| `/bin/true` | 1 min | 169 / 167 | 2,2 s | 0,8 | 0,4 |
| petit script shell | 1 min | 165 / 167 | 2,2 s | 1,0 | 0,6 |
| petit script Python | 5 min | 34 / 33 | 2,1 s | 1,7 | 1,4 |
| petit script Python | 1 min | **86** / 167 | **84 s** | 3,4 | 3,3 |

- **La première limite est le processeur que prennent les plugins.** Un plugin Python
  coûte ici environ 40 ms de processeur, même s'il ne fait rien : les 4 cœurs ne
  dépassent pas 86 checks par seconde. Tout continue, mais chaque check a plus d'une minute
  de retard.
- Mémoire réelle (PSS) : 1,2 Go en tout, dont broker 0,45 Go, scheduler 0,3 Go, arbiter
  0,2 Go, reactionner 0,14 Go, poller 0,1 Go.
- Démarrage : vérifier la configuration prend 6 à 10 s. Le scheduler a la sienne environ
  10 s après le départ de l'arbiter, et Livestatus montre tout après 20 à 30 s.
- Rétention : `retention.dat` fait 5 Mo. L'enregistrer prend 1 à 3 s. Pendant ce temps, le
  scheduler répond en 1 s environ au pire, et Livestatus ne ralentit pas.

La mémoire du scheduler et du broker monte pendant les quinze à vingt premiers
rechargements, puis se stabilise : comptez deux fois celle du départ. Avec 1 000 hôtes et
4 500 services, le scheduler passe de 160 à 290 Mo, puis ne bouge plus jusqu'au
trente-deuxième.

Pour cela, le conteneur et l'unité systemd du scheduler ont la variable d'environnement
`MALLOC_ARENA_MAX=2`. Si vous le lancez autrement, donnez-la-lui aussi : la bibliothèque C
garde sinon de la mémoire libre pour chaque thread, et le même scheduler atteint 1 Go après
32 rechargements, sans se stabiliser.

## Mesurer

- **StatsD** : les métriques internes de tous les daemons (files d'attente,
  latence, temps de traitement), voir
  [métriques](27-metriques.md#2-les-métriques-internes-de-shinken).
- **Livestatus** : la table `status` donne des compteurs globaux
  (`GET status`), voir [Livestatus](26-livestatus.md).
- **Latence** : la colonne `latency` des services (écart entre l'heure prévue
  et l'heure réelle d'un check) est le meilleur indicateur de saturation.
  Quelques secondes sont normales. Une latence qui grandit signale des pollers
  débordés, ou un poller qui ne répond plus. Aucun journal ne dit qu'un poller est
  débordé : surveillez cette valeur. Quand la charge baisse, le retard se résorbe seul.

```bash
printf 'GET services\nStats: avg latency\nStats: max latency\nStats: avg execution_time\n\n' \
    | nc -N 127.0.0.1 50000
```

La réponse donne la latence moyenne, la latence maximale et la durée moyenne d'un
check, en secondes : `1.66;2.92;0.41`.

## Le serveur lui-même

- Chaque daemon est un processus Python ; le poller crée en plus ses
  processus d'exécution. Comptez de la mémoire pour le scheduler
  (proportionnelle au nombre d'objets) et le broker (Livestatus garde l'état
  de tous les objets en mémoire).
- La base `livestatus.db` (historique) grossit avec le nombre d'événements :
  sa purge se règle par `max_logs_age` du module `logstore-sqlite` (voir
  [Livestatus](26-livestatus.md)).
