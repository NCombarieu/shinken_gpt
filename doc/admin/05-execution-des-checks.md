# Comment un check est exécuté et récolté

**Public :** administrateur de la supervision, niveau simple à avancé. Cette
page explique ce qui se passe **entre** la définition d'un service et
l'affichage de son état : qui décide, qui exécute, par où passe le résultat.
Pour les notions d'état (OK, SOFT/HARD…), lisez d'abord les
[concepts essentiels](02-concepts.md).

## En une phrase

Le **scheduler** décide *quand* vérifier, le **poller** *exécute* le plugin,
le scheduler *interprète* le résultat, le **broker** le *publie* (Thruk,
page d'état). Pour un check passif, rien n'est exécuté : le résultat arrive
de l'extérieur et rejoint le même circuit au niveau du scheduler.

```
                 ┌────────────────────── check ACTIF ──────────────────────┐
                 │                                                          │
  configuration  │  Scheduler ──(1) crée le check à l'heure prévue          │
  (arbiter) ────►│     │                                                    │
                 │     │  (2) le poller vient chercher le travail          │
                 │     ▼      GET /get_checks                               │
                 │  Poller ── worker ── (3) lance le plugin (sous-processus)│
                 │     │                                                    │
                 │     │  (4) renvoie le résultat  POST /put_results        │
                 │     ▼                                                    │
                 │  Scheduler ── (5) consomme : état, SOFT/HARD,           │
                 │     │             notifications, event handler           │
                 └─────┼────────────────────────────────────────────────────┘
                       │  (6) broks (changement d'état)
                       ▼
                    Broker ──► Livestatus ──► Thruk
                       ▲                         │
                       │ commande externe        │  PROCESS_SERVICE_CHECK_RESULT
                       └──────── check PASSIF ◄──┘  (script, Thruk, outil tiers)
```

## Le check actif, étape par étape

### 1. Le scheduler planifie

Au chargement de la configuration, le scheduler calcule pour chaque hôte et
service l'heure de son premier check. Pour éviter que tout parte à la même
seconde, ces premiers checks sont **étalés** sur
`max_service_check_spread` et `max_host_check_spread` minutes (5 dans le
`shinken.cfg` fourni, 30 si la ligne est absente).

> **Note** — C'est pour cela qu'un **nouvel** hôte ou service (tous, au premier
> démarrage) reste **PENDING** jusqu'à 5 minutes. Ce n'est pas une panne :
> attendez, ou forcez un check depuis Thruk. Après un redémarrage ou un
> rechargement, les objets déjà connus gardent leur état et l'heure de leur
> prochain check, grâce à la [rétention](25-retention.md). Après un arrêt plus long
> que leur intervalle, les checks en retard sont étalés de nouveau.

Ensuite, chaque check suivant est placé :

- `check_interval` minutes après le précédent en temps normal ;
- `retry_interval` minutes après pendant un état SOFT ;
- jamais en dehors de la `check_period` (le check est repoussé au début de
  la plage suivante).

L'unité est la minute parce que `interval_length` vaut 60 secondes. Un
`check_interval` à 0 supprime les checks actifs d'un service ; un hôte est
vérifié toutes les 5 minutes dans ce cas.

Au moment voulu, le scheduler crée un objet *check* qui contient la ligne
de commande **déjà résolue** : toutes les macros (`$HOSTADDRESS$`,
`$ARG1$`, `$USER1$`, `$SSHKEY$`…) sont remplacées par le scheduler. Le
poller ne voit jamais une macro, seulement la commande finale.

Le check passe par les états internes suivants, visibles dans les journaux
en mode debug :

| État | Signification |
|---|---|
| `scheduled` | créé, en attente de son heure |
| `inpoller` | pris par un poller, en cours d'exécution |
| `waitconsume` | résultat revenu, pas encore interprété |
| `zombie` | interprété, sera supprimé |

### 2. Le poller vient chercher le travail

Le poller **tire** le travail : toutes les `polling_interval` secondes (1
par défaut), il appelle `GET /get_checks` sur chaque scheduler qu'il sert.
Le scheduler lui donne les checks dont l'heure est arrivée.

Deux filtres décident quel poller reçoit quel check :

- le **realm** : un poller ne sert que les schedulers de son realm ;
- les **poller_tags** : un service qui porte `poller_tag DMZ` n'est confié
  qu'à un poller déclaré avec `poller_tags DMZ`. Un service sans tag va à
  un poller qui accepte `None` (valeur par défaut). Majuscules et minuscules
  comptent. Si aucun poller n'a le tag, la configuration est refusée
  (`Services exist with poller_tag DMZ but no poller got this tag`). C'est
  ainsi qu'on fait exécuter certains checks depuis un poller placé dans une
  autre zone réseau (voir
  [architecture distribuée](20-architecture-distribuee.md)).

> **Note** — Un poller déclaré `passive 1` fonctionne à l'envers : c'est le
> scheduler qui lui pousse le travail (`/push_actions`) et vient chercher
> les résultats (`/get_returns`). Utile quand le poller est derrière un
> pare-feu qui interdit les connexions sortantes vers le scheduler.

### 3. Un worker lance le plugin

Dans le poller, les checks sont répartis entre des **workers** : des
processus enfants dont chacun exécute jusqu'à `processes_by_worker` (256)
plugins en parallèle. Le nombre de workers est fixé par `max_workers` dans
la définition du poller (`etc/pollers/`) ; `0` signifie « un par
processeur ». Ils sont tous créés au démarrage et maintenus à ce nombre.

Pour chaque check, le worker lance un sous-processus :

- **sans shell** si la commande ne contient aucun caractère spécial : la
  ligne est découpée comme le ferait un shell (guillemets respectés) et le
  programme est exécuté directement ;
- **avec `/bin/sh -c`** si elle contient, hors guillemets, l'un des
  caractères ``! $ ^ & * ( ) ~ [ ] | { } ; < > ? ` ``. Entre guillemets
  doubles, seuls `$` et `` ` `` comptent. Une redirection, un pipe ou une
  variable d'environnement fonctionnent donc, au prix d'un shell
  supplémentaire. Un script sans première ligne `#!` passe aussi par le shell.

Le plugin hérite de l'environnement du conteneur poller : utilisateur
`shinken` (UID 10001), `HOME=/var/lib/shinken`, répertoire de travail du
daemon. Il ne reçoit **aucun terminal** : un plugin qui demande un mot de
passe ou une confirmation échoue, ou reste bloqué jusqu'au timeout.

Le worker lit la sortie standard. La sortie d'erreur n'est utilisée que si la
sortie standard est vide. Deux limites s'appliquent :

- au-delà de 1 Mio par flux, la suite est lue mais jetée. La sortie se
  termine alors par `[output truncated, only the first 1048576 bytes were
  kept]` et le journal du poller contient un avertissement ;
- le résultat est ensuite coupé à `max_plugins_output_length` caractères
  (65 536 dans le `shinken.cfg` fourni, 8 192 si la ligne est absente).

### 4. Délais dépassés et codes retour anormaux

| Situation | Ce que fait Shinken | État affiché |
|---|---|---|
| Le plugin dépasse `service_check_timeout` (60 s) ou `host_check_timeout` (30 s) | tue **tout le groupe de processus** du plugin (lui et ses enfants) | `timeout_exit_status` (2 = CRITICAL) avec la sortie `(Service Check Timed Out)` |
| Code retour 0, 1, 2 ou 3 | normal | OK, WARNING, CRITICAL, UNKNOWN |
| Plugin introuvable ou non exécutable | le check échoue sans être lancé | **CRITICAL**, sortie `[Errno 2] No such file or directory: '…'` ou `[Errno 13] Permission denied: '…'` |
| Même cas, mais la commande passe par le shell | code 127 ou 126 ramené à 3 | UNKNOWN, sortie `/bin/sh: 1: …: not found` |
| La machine du poller manque de descripteurs, de processus ou de mémoire | le worker réessaie chaque seconde | rien ne change ; UNKNOWN avec l'erreur, par exemple `[Errno 24] Too many open files`, si aucune commande n'a pu démarrer pendant 30 s |
| Autre code retour hors de 0 à 3 (255 erreur SSH…) ou plugin tué par un signal | ramené à 3 | UNKNOWN, avec la sortie du plugin ou, s'il n'a rien écrit, `Abnormal termination with code: N` |
| Guillemet non fermé dans la commande | non lancé | UNKNOWN, `Not a valid shell command: No closing quotation` |
| Commande vide après remplacement des macros | non lancé | UNKNOWN, `The command is empty` |
| Aucune sortie, code 0 à 3 | — | sortie vide, l'état suit le code retour |

> **Attention** — Dans une commande avec un pipe (`plugin | grep …`), le code
> retour est celui du **dernier** programme. Un plugin introuvable donne alors
> OK. Mettez ce genre de traitement dans un script à vous, qui contrôle les
> erreurs.

> **Attention** — Le timeout du plugin et celui de Shinken sont deux choses
> différentes. `check_by_ssh -t 15` abandonne au bout de 15 s et rend
> lui-même UNKNOWN ou CRITICAL avec un message clair ; si vous l'oubliez, le
> plugin peut attendre jusqu'aux 60 s de Shinken et vous n'aurez que
> `(Service Check Timed Out)`. Donnez toujours au plugin un délai plus court
> que celui de Shinken.

### 5. Le résultat revient au scheduler

Le worker dépose le résultat dans une file ; le poller les renvoie par lot
au scheduler (`POST /put_results`). Si un poller meurt avec des checks en
cours, le scheduler les considère **orphelins** après `time_to_orphanage`
secondes (300 par défaut, réglable par hôte ou service) et les replanifie. Son
journal l'indique : `… never came back for the satellite 'poller-master'`.

Si c'est seulement un **worker** qui meurt (mémoire épuisée, par exemple), le
poller en crée un autre et relance ses checks. Le reactionner, lui, ne relance
pas une notification ou un event handler déjà commencé, pour ne pas l'exécuter
deux fois : il écrit une erreur dans son journal
(`… died while it was running the notification …, I do not run it again`).

### 6. Le scheduler interprète

C'est là, et seulement là, que le résultat devient un état :

1. la sortie est découpée : première ligne = message (*Status
   Information*), texte après `|` = **perfdata**, lignes suivantes =
   *long output* ;
2. le code retour donne l'état ; le compteur de tentatives est mis à jour
   (SOFT 1/3, 2/3, puis HARD) ;
3. en cas de problème ou de retour à la normale : **event handler** éventuel ;
   puis détection de **flapping** ;
4. si l'état est HARD et notifiable : création d'une **notification**,
   confiée au **reactionner** exactement comme un check l'est au poller ;
5. pour un hôte en échec : vérification des **parents** (DOWN ou
   UNREACHABLE) ; pour un service : prise en compte des **dépendances** ;
6. émission d'un **brok** (message d'état) que le broker récupère.

### 7. Le broker publie

Le broker vient chercher les broks (`GET /get_broks`) et les donne à ses
modules : **Livestatus** (que lit Thruk), la page d'état intégrée,
l'historique SQLite. Thruk n'interroge jamais le scheduler : il voit ce que
Livestatus sait, donc avec un décalage d'une à deux secondes.

## Le check passif

Un check passif est un résultat **soumis** à Shinken au lieu d'être mesuré
par lui. Le chemin, du point de vue du code :

```
Script / Thruk / outil tiers
   │  COMMAND [horodatage] PROCESS_SERVICE_CHECK_RESULT;hôte;service;code;sortie|perfdata
   ▼
Broker (module Livestatus, port 50000)
   │  l'arbiter interroge le broker : GET /get_external_commands
   ▼
Arbiter : trouve le scheduler qui gère cet hôte
   │  POST /run_external_commands
   ▼
Scheduler : traite le résultat EXACTEMENT comme un résultat de poller
            (étape 6 ci-dessus : SOFT/HARD, notifications…)
```

Points importants :

- **Rien n'est exécuté**, donc ni poller, ni plugin, ni timeout. Le code
  retour et la sortie sont ceux que l'émetteur a choisis.
- Le service doit accepter les résultats passifs
  (`passive_checks_enabled 1`, valeur par défaut) ; on désactive en général
  les checks actifs (`active_checks_enabled 0`).
- Un service passif dont l'émetteur s'arrête ne change **jamais d'état**
  tout seul. C'est le rôle de la **fraîcheur** (*freshness*) : avec
  `check_freshness 1` et `freshness_threshold` (secondes), si aucun résultat
  n'est arrivé à temps, le scheduler exécute **activement** la
  `check_command` du service, typiquement
  `check_dummy!2!Aucun résultat depuis 26 h`. Un service passif sans
  freshness est un angle mort.
- La commande peut arriver par Livestatus (port 50000), par le tube nommé
  `nagios.cmd` (module `named-pipe`) ou depuis un bouton de Thruk
  (*Submit passive check result*). Livestatus et `nagios.cmd` n'ont **pas
  d'authentification** : ne les exposez jamais hors du serveur.

Procédure complète, exemple de sauvegarde nocturne et soumission à
distance par SSH : [checks passifs et commandes externes](15-checks-passifs-commandes-externes.md).

### Actif ou passif : que choisir ?

| Situation | Choix |
|---|---|
| Shinken peut joindre la cible et y lancer une mesure | **actif** (cas normal) |
| Le résultat n'existe qu'à la fin d'un traitement (sauvegarde, batch, synchro) | **passif** + freshness |
| La cible ne peut pas être jointe depuis le serveur (réseau isolé, NAT) | **passif** poussé par la cible, ou **poller** placé dans ce réseau |
| Un logiciel tiers détecte déjà le problème (antivirus, application) | **passif** |
| Vous voulez un « battement de cœur » d'une application | **passif** + freshness courte |

## Le cas des hôtes

Un hôte se vérifie comme un service (sa `check_command`, souvent
`check_host_alive` ou `check_tcp!22`), avec trois particularités :

- un hôte n'a pas d'état WARNING : code 1 = UP (DOWN avec
  `use_aggressive_host_checking=1`), 2 et 3 = DOWN ;
- un hôte sans `check_command` est **supposé UP** (check interne
  `_internal_host_up`, sortie `Host assumed to be UP`) ;
- quand un service d'un hôte passe en erreur, Shinken vérifie aussitôt
  l'hôte pour savoir si c'est le service ou la machine entière qui est en
  panne.

### Un hôte jamais vérifié

| Réglage de l'hôte | Ce qui se passe |
|---|---|
| `check_command _internal_host_up` | rien n'est lancé, l'hôte est toujours UP. Pour une machine qui ne répond ni au ping ni sur un port, et pour un hôte qui ne sert qu'à regrouper des services |
| `active_checks_enabled 0` | l'hôte reste PENDING jusqu'à un [résultat passif](15-checks-passifs-commandes-externes.md) |

Dans les deux cas, Shinken ne voit pas la panne de la machine : chacun de ses services
donne sa propre alerte.

```
define host {
    use             generic-host
    host_name       onduleur-salle-b
    alias           Onduleur, lu par un autre serveur
    check_command   _internal_host_up
}
```

### L'état affiché avant le premier résultat

Un objet jamais vérifié est PENDING, et compte comme UP ou OK. `initial_state` donne un
autre état (`o`, `d`, `u` pour un hôte ; `o`, `w`, `c`, `u` pour un service) et
`initial_output` le texte qui l'accompagne. C'est utile pour un résultat qui n'arrive
qu'une fois par jour :

```
define service {
    use                     generic-service
    host_name               srv-bdd-01
    service_description     Sauvegarde de nuit
    check_command           check_dummy!3!Aucune sauvegarde reçue
    active_checks_enabled   0
    check_freshness         1
    freshness_threshold     93600
    initial_state           u
    initial_output          En attente de la première sauvegarde
}
```

Cet état ne donne pas de notification, et les interfaces peuvent encore écrire
« Pending ». Un premier résultat en échec est alors confirmé (HARD) tout de suite, sans
attendre `max_check_attempts`.

## Où regarder quand un check ne se comporte pas comme prévu

| Question | Où regarder |
|---|---|
| Quelle commande exacte a été lancée ? | Thruk, page du service, carte *Check Command* / *Expanded Command* (voir [Thruk : comptes et droits](../thruk/03-comptes-et-droits.md) pour l'afficher) |
| Le plugin marche-t-il à la main ? | relancer la commande **dans le conteneur poller** : `podman-compose exec poller <commande>` (avec les quadlets : `podman exec shinken-poller <commande>`) |
| Quand a-t-il tourné, quand tournera-t-il ? | Thruk : *Last Check Time*, *Next Scheduled Check* |
| Le poller exécute-t-il quelque chose ? | journal du poller ; latence dans *Performance Info* de Thruk |
| Un résultat passif est-il arrivé ? | journal de l'arbiter : ligne `EXTERNAL COMMAND` ; voir [vérifier qu'une commande est arrivée](15-checks-passifs-commandes-externes.md#vérifier-quune-commande-est-arrivée) |
| Une notification est-elle partie ? | journal du **scheduler**, voir [notifications](17-notifications.md) |

## Suite

- [Superviser à distance : SSH, NRPE, HTTPS, API](06-checks-a-distance.md) :
  qui se connecte où, avec quel compte et quelle clé.
- [Écrire son propre plugin](16-ecrire-un-plugin.md).
- [Performances](24-performances.md) : workers, latence, dimensionnement.
