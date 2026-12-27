# Rétention de l'état

**Public :** administrateur de la supervision et exploitant, niveau expert.

## Ce qui est conservé

Le scheduler garde en mémoire l'état vivant de la supervision. Sans
rétention, il serait perdu à chaque redémarrage du scheduler **et à chaque
rechargement de la configuration** (qui renvoie une configuration neuve au
scheduler) : les downtimes disparaîtraient et les problèmes acquittés seraient
renotifiés.

| Conservé | Perdu au redémarrage ou au rechargement |
|---|---|
| états, sorties et numéro de tentative (SOFT/HARD) des hôtes et services | résultat des checks en cours d'exécution ; le suivant vient à l'heure normale, un intervalle plus tard au maximum |
| acquittements, commentaires, downtimes des hôtes et services | event handlers que le reactionner n'a pas encore pris (ils ne sont pas lancés) |
| downtimes des contacts | date d'un check planifié à la main au-delà d'un intervalle (il est lancé plus tôt) |
| historique de flapping, notifications en cours. Un message confié au reactionner dans les deux secondes avant l'arrêt du scheduler part une seconde fois, une minute après son retour | |
| réglages d'un hôte, d'un service ou d'un contact changés par une commande externe (voir ci-dessous) | |
| réglages globaux changés par une commande externe : `DISABLE_NOTIFICATIONS`, `STOP_EXECUTING_HOST_CHECKS`… (voir ci-dessous) | |

### Un réglage changé depuis Thruk l'emporte sur la configuration

Une commande externe (Thruk, `nagios.cmd`) peut changer :

- pour un hôte ou un service, l'**activation** des checks actifs, des checks
  passifs, des notifications, de l'event handler, de la détection du flapping,
  des données de performance, de la commande d'obsession ;
- pour un hôte ou un service, les **valeurs** suivantes : commande de check,
  event handler, `check_interval`, `retry_interval`, `max_check_attempts`,
  `check_period`, `notification_period`, macros personnalisées ;
- pour un contact : ses notifications d'hôtes et de services, leurs périodes,
  ses macros personnalisées.

La rétention garde ce choix. Tant qu'il existe, changer la même directive dans
`etc/` n'a **aucun effet**. Un réglage qu'aucune commande n'a changé suit
toujours la configuration.

Pour annuler tous les changements d'un objet et revenir à la configuration,
envoyez `CHANGE_HOST_MODATTR;<hôte>;0` ou
`CHANGE_SVC_MODATTR;<hôte>;<service>;0` (voir
[envoyer une commande](15-checks-passifs-commandes-externes.md)). Il n'y a pas
d'équivalent pour un contact : refaites l'action inverse.

### Une fonction coupée pour toute la supervision le reste

`DISABLE_NOTIFICATIONS`, `DISABLE_EVENT_HANDLERS`, `STOP_EXECUTING_HOST_CHECKS`
et les autres commandes globales restent en vigueur après un redémarrage ou un
rechargement, comme avec Nagios. Le scheduler le rappelle à chaque
démarrage :

```
The retention keeps what the external commands changed for all the hosts and services: enable_notifications=0
```

Refaites l'action inverse (`ENABLE_NOTIFICATIONS`…) à la fin de votre
intervention. Pour revenir à la configuration à chaque redémarrage, mettez
`use_retained_program_state=0` dans `shinken.cfg`.

### Commandes et périodes supprimées

Une commande ou une période est gardée par son nom. Si ce nom n'existe plus
dans la configuration, Shinken reprend la valeur de `etc/` et écrit
`… that an external command gave to … does not exist any more` dans le journal
du scheduler.

## Le module `retention-pickle`

La configuration fournie active le module `retention-pickle` sur le
scheduler (`etc/schedulers/scheduler-master.cfg`, ligne `modules`). Il est
défini dans `etc/modules/` :

```
define module {
    module_name     retention-pickle
    module_type     pickle_retention_file
    path            /var/lib/shinken/retention.dat
}
```

| Moment | Action |
|---|---|
| démarrage du scheduler | lecture |
| réception d'une nouvelle configuration | sauvegarde, puis lecture : l'état des objets qui existent toujours est restauré |
| toutes les `retention_update_interval` minutes (`shinken.cfg`, 60) | sauvegarde |
| commande externe `SAVE_STATE_INFORMATION` | sauvegarde |
| arrêt propre du scheduler | sauvegarde |

Un arrêt brutal (coupure, `kill -9`) fait perdre ce qui s'est passé depuis la
dernière sauvegarde. Réduisez `retention_update_interval` si une heure est trop
longue. À `0`, seules restent les sauvegardes d'arrêt, de rechargement et de
commande externe.

Le fichier est dans le volume de données (`/var/lib/shinken`), conservé lors
des recréations de conteneurs. Il fait partie de la
[sauvegarde](../exploitation/05-sauvegarde-restauration.md).

## Fichiers présents dans le volume

| Fichier | Contenu |
|---|---|
| `retention.dat` | dernière sauvegarde. L'écriture est atomique (fichier temporaire puis renommage) : un arrêt brutal ne laisse pas de fichier tronqué. |
| `retention.dat.bak` | sauvegarde précédente |
| `retention.dat.corrupt-<date>` | fichier dont le contenu est illisible, mis de côté |
| `retention.dat.unreadable-<date>` | fichier que le daemon n'a pas pu ouvrir (droits, disque), mis de côté |
| `.retention.dat.<lettres>.tmp` | enregistrement en cours. Un arrêt brutal, ou une panne du serveur de fichiers, peut en laisser un : supprimez-le s'il a plus d'une heure. |
| `retention.dat.lock` | verrou, toujours vide, présent seulement avec [plusieurs schedulers](#plusieurs-schedulers). Ne le supprimez pas pendant qu'ils tournent. |

Quand `retention.dat` est inutilisable, le scheduler le renomme, écrit une
erreur dans son journal et charge `retention.dat.bak`. Rien n'est écrasé. Les
trois derniers fichiers de chaque sorte sont gardés, les plus anciens sont
supprimés.

```
[PickleRetention] Cannot read retention file /var/lib/shinken/retention.dat: …
[PickleRetention] This file is kept as /var/lib/shinken/retention.dat.corrupt-20270104-091500
[PickleRetention] Loading the previous retention file
```

Un fichier `unreadable` est peut-être intact : corrigez les droits, arrêtez le
scheduler, renommez-le `retention.dat`, redémarrez.

### Repartir de zéro

Arrêtez le scheduler, supprimez `retention.dat`, redémarrez. Tous les objets
reviennent à PENDING ; les acquittements et les downtimes sont perdus. Si plusieurs
schedulers ont ce fichier, arrêtez-les tous.

```bash
podman-compose stop scheduler
podman-compose run --rm --no-deps scheduler rm /var/lib/shinken/retention.dat
podman-compose start scheduler
```

L'ordre compte : le scheduler réécrit le fichier quand il s'arrête. L'arbiter lui
renvoie la configuration en une à deux minutes ; pour ne pas attendre, ajoutez
`podman-compose restart arbiter`.

## Rechargement de la configuration

Un objet **renommé** est un nouvel objet pour Shinken : son état,
ses acquittements et ses downtimes ne sont pas repris. Un objet supprimé
perd son état. Les autres sont restaurés.

## Plusieurs schedulers

Donnez le **même fichier** à tous les schedulers, de secours compris : même `path`,
dans un dossier commun. Un hôte qui change de scheduler garde alors son état. C'est déjà
le cas pour les conteneurs d'une même pile, qui ont le même volume. Sur plusieurs
machines, il faut un système de fichiers partagé.

Chaque scheduler y remplace l'état de **ses** hôtes et garde celui des autres. Un verrou,
`retention.dat.lock`, les fait passer l'un après l'autre.

| Ce qui arrive | L'état dans le fichier |
|---|---|
| un hôte change de scheduler : ajout, retrait, renommage, reprise par un secours | il attend le nouveau scheduler 1 h 15 |
| un scheduler s'arrête, la configuration ne change pas | il reste 30 jours |
| tout est arrêté | il reste : ces deux délais ne courent pas |
| un hôte est supprimé de la configuration | il disparaît à l'enregistrement suivant |
| deux schedulers ont les mêmes hôtes (machine gelée, coupure du réseau) | c'est celui du dernier scheduler qui les a reçus de l'arbiter, tant qu'il enregistre |

1 h 15, c'est `retention_update_interval` (60 minutes) plus un quart.

Cas rare : un scheduler reçoit les hôtes d'un autre et meurt avant son premier enregistrement,
qui a lieu dans l'heure. Leur état peut alors n'attendre que 1 h 15, même si tout est arrêté.
Si un hôte passe à un scheduler qui est seul à se servir du fichier, son état est perdu.

Quand l'arbiter répartit autrement les hôtes, l'ancien scheduler enregistre leur état et
le nouveau le lit 2 secondes plus tard. Sur une grosse installation, l'ancien peut être en
retard : le nouveau lit alors l'enregistrement précédent, jusqu'à une heure plus vieux.
Pour ne rien perdre, envoyez la
[commande externe](15-checks-passifs-commandes-externes.md) `SAVE_STATE_INFORMATION`
et attendez quelques secondes avant de recharger une configuration qui ajoute des hôtes ou
un scheduler.

### Très gros parcs

Chaque scheduler relit et réécrit l'état de **tous** les hôtes, l'un après l'autre. À un
arrêt commun, ces durées s'ajoutent : comptez 1,5 seconde par scheduler et par tranche de
20 000 services au total. Mesures sur une machine de quatre cœurs :

| Parc | Attente du dernier scheduler | Mémoire de chaque scheduler pendant l'enregistrement |
|---|---|---|
| 2 schedulers, 20 000 services au total | 3 secondes | 0,4 Go |
| 4 schedulers, 80 000 services au total | 22 secondes | 1,3 Go |
| 8 schedulers, 64 000 services au total | 36 secondes | 1,1 Go |

Un scheduler ne répond pas pendant ce temps. Il attend son tour 45 secondes au plus,
car il est tué 60 secondes après la demande d'arrêt. Si vous approchez de 30 secondes,
donnez des [fichiers séparés](#fichiers-séparés). Les enregistrements périodiques, eux,
sont répartis dans le temps : ils ne s'attendent pas.

Si le verrou n'est pas possible, ou n'arrive pas en 45 secondes, le scheduler enregistre
sans lui et écrit ce message. Deux enregistrements au même moment peuvent alors
s'écraser, et un scheduler perd ce qui a changé depuis son enregistrement précédent :

```
[PickleRetention] Cannot lock /var/lib/shinken/retention.dat.lock: …
```

### Quand le serveur de fichiers ne répond plus

Avec plusieurs schedulers et un partage NFS arrêté ou injoignable, les checks et les
notifications continuent, mais plus rien n'est enregistré. À l'enregistrement suivant, le
scheduler attend la réponse 45 secondes au plus, et les checks prennent ce retard. Il essaie de
nouveau à chaque enregistrement : 15 secondes de plus chaque fois avec les options de montage
conseillées, aucune avec un montage `hard`. Tout reprend seul au retour du serveur.

```
[PickleRetention] Retention file /mnt/shinken/retention/retention.dat creation failed: [Errno 110] The file system does not answer: …
```

Si le serveur tombe **pendant** un enregistrement, ce qui est rare, le scheduler attend plus
longtemps : 3 à 4 minutes avec ces options et un fichier d'une centaine de Mo, jusqu'au retour du
serveur avec un montage `hard`.

| Pendant la panne du serveur | L'état |
|---|---|
| rechargement de la configuration | gardé : le scheduler reprend celui qu'il a en mémoire, et écrit `The last save failed: the states of my hosts come from the memory of the scheduler` |
| arrêt ou mort du scheduler | ce qui a changé depuis le dernier enregistrement est perdu |
| démarrage d'un scheduler, ou reprise par un secours | il attend le serveur 2 minutes au plus, et 90 secondes de plus si ce serveur vient de démarrer. Sans réponse, il démarre **sans aucun état** : les problèmes connus sont notifiés de nouveau, les acquittements et les downtimes n'existent plus |

Tant que le serveur est en panne, **ne redémarrez donc pas les schedulers**. Après une coupure de
courant, démarrez le serveur avant eux, s'il lui faut plus de 2 minutes. Si l'un d'eux a démarré
sans état, l'ancien fichier est encore entier au retour du serveur, jusqu'au premier
enregistrement. Il reste ensuite dans `retention.dat.bak`, jusqu'au deuxième.

Comment monter un partage NFS :
[haute disponibilité](../exploitation/15-haute-disponibilite.md#la-rétention-sur-nfs). Un
scheduler seul, sans secours, n'en a pas besoin : gardez-lui un fichier local, car rien ne le
protège d'un serveur muet.

### Fichiers séparés

Un hôte qui change de scheduler repart alors sans état, même s'il revient plus tard : ce que
le premier scheduler sait de lui est dépassé. Un ancien acquittement ne revient que si l'hôte
est de retour en moins de 2 h 15 : 1 h 15, et le temps jusqu'à l'enregistrement suivant.

- Donnez au scheduler de secours le fichier de celui qu'il remplace. S'il en remplace
  plusieurs, il n'a l'état que des hôtes de l'un d'eux.
- Avant de remettre en service un scheduler arrêté, mort ou retiré, supprimez son fichier si
  un autre a eu ses hôtes depuis, avec un autre fichier. C'est vrai aussi pour un secours qui
  s'est arrêté pendant qu'il travaillait. Sinon, un ancien acquittement peut faire taire un
  nouveau problème.
- Si tout s'arrête pendant qu'un secours travaille, coupure de courant comprise, supprimez son
  fichier une fois que le premier scheduler a repris ses hôtes.
- Quand vous retirez un scheduler, supprimez aussi son fichier, même si un secours s'en sert,
  une fois que ses hôtes sont sur un autre scheduler.
- Un fichier supprimé est peut-être aussi celui d'un scheduler qui travaille : envoyez aussitôt
  la commande externe `SAVE_STATE_INFORMATION`. Sinon, s'il est tué avant son enregistrement
  suivant, dans l'heure, ses hôtes perdent leur état.
- Quand vous séparez un fichier commun, partez de fichiers vides, ou ne changez pas la
  répartition des hôtes pendant 30 jours, pour la même raison.

Voir aussi [architecture distribuée](20-architecture-distribuee.md) et
[haute disponibilité](../exploitation/15-haute-disponibilite.md).

## Reprise d'un fichier de Shinken 2.4 (Python 2)

Le module relit un `retention.dat` produit par Shinken 2.4 (Python 2) :
copiez-le dans le volume, conteneurs arrêtés, avant le premier démarrage.
Procédure complète dans le
[guide de migration](../migration-depuis-shinken-master.md).

Le chemin inverse (relire dans Shinken 2.4 un fichier écrit par cette version) a été
essayé : états, acquittements, downtimes et commentaires sont repris. Voir le
[retour arrière](../migration-depuis-shinken-master.md#retour-arrière), et gardez une copie
du fichier d'avant la migration.

## Vérifier que la rétention fonctionne

1. Poser un downtime sur un service (voir
   [la page dédiée](04-acquitter-et-planifier-un-downtime.md)).
2. Redémarrer le scheduler : `podman-compose restart scheduler`.
3. Après quelques secondes, le downtime est toujours visible dans Thruk.

Le chargement et chaque sauvegarde sont écrits dans le journal du scheduler, au
niveau INFO :

```bash
podman-compose exec scheduler grep PickleRetention /var/log/shinken/schedulerd.log
```
