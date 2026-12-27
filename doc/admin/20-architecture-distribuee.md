# Architecture distribuée : realms, tags et daemons de secours

**Public :** administrateur de la supervision, niveau expert. Ces réglages
concernent aussi l'exploitant système (déploiement des daemons
supplémentaires, réseau).

Le déploiement fourni fait tourner un exemplaire de chaque daemon sur une
seule machine. Shinken sait répartir la charge et la supervision sur
plusieurs machines ; cette page décrit les mécanismes et leurs limites dans
cette version.

## Daemons supplémentaires : la règle de base

Chaque daemon est déclaré dans `etc/<type>s/` (`define poller { … }`) avec
son **adresse** et son **port**. L'arbiter se connecte à chacun, lui envoie
sa part de configuration et vérifie régulièrement qu'il est vivant : un test
toutes les `check_interval` secondes, mort après `max_check_attempts` échecs.

```
define poller {
    poller_name         poller-dmz
    address             192.0.2.70
    port                7771
    realm               All
    poller_tags         dmz
}
```

Trois règles pour un daemon sur une autre machine :

- **La même version de Shinken partout.** Les daemons échangent des données
  dont le format change d'une version à l'autre.
- **Le même secret partout.** Un daemon refuse toute requête sans le secret
  partagé. Créez-le une fois avec `shinken-secret create`, puis copiez le fichier
  `shared_secret` sur chaque machine.
- **Un réseau privé, ou HTTPS.** Sans `use_ssl`, tout passe en clair, secret
  compris : le port du daemon ne doit être joignable que par un réseau dédié
  ou un VPN. Avec `use_ssl=1`, mettez l'option dans `shinken.cfg` et dans
  chaque `etc/daemons/*.ini`. Les daemons déclarés suivent `shinken.cfg`, sauf
  s'ils ont leur propre ligne `use_ssl`.

Copie du secret, certificats, pare-feu : voir
[sécurité](../exploitation/09-securite.md).

Écrivez dans `address` un nom ou une adresse que **toutes** les machines
peuvent joindre. Avec `localhost`, chaque machine chercherait le daemon chez
elle.

> **Note — conteneurs.** Au démarrage, chaque conteneur adapte une copie de
> la configuration : un daemon déclaré avec l'adresse `localhost` reçoit le
> nom de son conteneur sur le réseau Podman (le rôle pour les daemons
> `<rôle>-master`, sinon son nom, par exemple `poller-2`). Une adresse
> explicite (nom ou IP) n'est jamais modifiée. Pour ajouter un daemon dans
> la même pile, nommez son service compose ou son quadlet comme le daemon.
> Voir [configuration du déploiement](../exploitation/02-configuration.md).

## Pollers et reactionners spécialisés : les tags

Un **tag** réserve des checks à certains pollers : par exemple un poller
installé dans une DMZ, seul à pouvoir joindre les machines qui s'y
trouvent.

1. Marquer les hôtes (ou services, ou commandes) concernés :

   ```
   define host {
       use             generic-host
       host_name       srv-dmz-01
       address         192.0.2.72
       poller_tag      dmz
   }
   ```

   Les services d'un hôte héritent de son `poller_tag`, s'ils n'ont pas le
   leur.

2. Déclarer un poller qui traite ce tag : `poller_tags  dmz`. Le nom est
   comparé exactement : `DMZ` et `dmz` sont deux tags. Un tag qu'aucun poller
   ne traite est une erreur de configuration.

Un poller sans `poller_tags` ne traite que les objets **sans** tag (valeur
`None`). Pour qu'un poller traite les deux : `poller_tags  None,dmz`.

Les **reactionners** fonctionnent de même avec `reactionner_tag` (sur les
commandes de notification ou d'event handler, ou les objets) et
`reactionner_tags` : par exemple un reactionner qui dispose d'un modem SMS.
Si aucun reactionner ne traite un tag, la notification ne part pas.
`shinken-arbiter -v` ne donne alors qu'un avertissement :
`the command … has the reactionner_tag … but no reactionner got this tag`.

Un `poller_tag` peut aussi être posé sur une **commande** : tous les checks
qui l'utilisent partent vers le poller dédié (une commande qui exige un
logiciel installé sur un seul poller). Le même avertissement existe pour lui.

## Realms : supervision multi-sites

Un **realm** est un sous-ensemble autonome de la supervision : ses hôtes,
ses schedulers, ses pollers, ses reactionners. Cas typique : un siège et des
agences, chaque agence ayant son propre scheduler et ses pollers pour ne pas
dépendre du réseau étendu.

Le realm `All` existe déjà dans `etc/realms/all.cfg` : modifiez ce fichier au
lieu d'en ajouter un second.

```
define realm {
    realm_name      All
    realm_members   Siege,Agence-Lyon
    default         1
}

define realm {
    realm_name      Agence-Lyon
}

define realm {
    realm_name      Siege
}
```

Chaque daemon et chaque hôte appartient à un realm (directive `realm`) ;
sans directive, c'est le realm `default`. L'arbiter répartit les hôtes d'un
realm entre **ses** schedulers, et un scheduler ne confie le travail qu'aux
pollers et reactionners de son realm. Ceux d'un realm parent le prennent aussi
s'ils ont `manage_sub_realms 1` (les fichiers fournis mettent `0`).

Le broker central doit voir tous les realms : placez-le dans le realm de plus
haut niveau avec `manage_sub_realms 1`, comme dans le fichier fourni.

Des hôtes liés (parents, dépendances, business rules) doivent être dans le même
realm.

> **Note** — Un realm n'est pas une frontière de sécurité : tous les daemons
> ont le même secret. Qui contrôle un daemon peut commander tous les autres.

## Plusieurs schedulers

Avec plusieurs schedulers dans un realm, l'arbiter répartit les hôtes :

- un hôte, ses services et tout ce qui lui est lié (parents, dépendances,
  business rules) restent ensemble sur le même scheduler ;
- les groupes ainsi formés sont répartis selon leur charge (nombre d'hôtes et
  de services) et le `weight` de chaque scheduler. `weight 2` reçoit deux fois
  plus de travail que `weight 1`, `weight 0` ne reçoit rien ;
- tant que la configuration ne change pas, chaque scheduler reçoit toujours les
  mêmes hôtes, même si un autre est arrêté.

Une chaîne de parents qui relie tout le parc met donc tout sur un seul
scheduler. `shinken-arbiter -v` donne le nombre de groupes :
`Number of hosts in the realm All: 120 (distributed in 34 linked packs)`.

> **Attention** — Ajouter des hôtes, ou ajouter ou retirer un scheduler, peut changer
> la répartition **dans leur realm** ; les autres realms ne bougent pas. Un hôte qui
> change de scheduler garde ses états, acquittements et downtimes si tous les schedulers
> ont le **même fichier** de rétention. Sinon, il les perd. Voir
> [rétention](25-retention.md#plusieurs-schedulers).

Avant de retirer un scheduler de la configuration, arrêtez-le : il enregistre l'état de
ses hôtes, et les autres le reprennent. L'arbiter n'arrête pas un daemon qu'il ne connaît
plus.

## Daemons de secours (spare)

Un daemon déclaré avec `spare 1` reste inactif tant que le daemon principal
de même type répond. Si l'arbiter constate que ce dernier est mort, il confie
sa configuration à un spare du même realm. Pour un scheduler, un spare d'un
realm parent convient aussi.

```
define scheduler {
    scheduler_name      scheduler-secours
    address             192.0.2.71
    port                7768
    spare               1
    realm               All
}
```

Délais de bascule, état conservé, arbiter de secours, procédure d'essai : voir
[haute disponibilité](../exploitation/15-haute-disponibilite.md).

> **Limites.** Un script du projet teste la bascule avec tous les daemons sur
> **une** machine. Elle n'est testée ni sur plusieurs machines, ni avec HTTPS.
> Essayez-la avant de vous y fier. Le déploiement fourni (une pile Podman sur
> une machine) ne l'utilise pas : plusieurs machines demandent une
> [installation avec les paquets](../exploitation/14-installation-native.md) ou
> vos propres conteneurs.

## Poller « passif »

Par défaut, le poller **va chercher** le travail auprès du scheduler
(il doit pouvoir joindre le port 7768 du scheduler). Avec `passive 1` sur le
poller, c'est le scheduler qui lui **pousse** les checks : utile quand le
poller est derrière un pare-feu qui interdit les connexions sortantes vers le
scheduler. L'arbiter **et** le scheduler doivent alors joindre le port 7771 du
poller. Un reactionner accepte aussi `passive 1`.

Un poller passif de secours refuse le travail tant que les autres vivent. Le scheduler
l'écrit une fois, `The poller … takes no action for now`, et essaie toutes les 5 secondes.

## Pour aller plus loin

- [Performances](24-performances.md) : dimensionner pollers et workers.
- [Architecture du code](../dev/architecture.md) : qui parle à qui, et
  comment.
