# Journal des décisions

**Public :** développeur ou administrateur qui se demande « pourquoi est-ce ainsi ? ».
Chaque entrée donne la situation, le choix et ce qu'il entraîne.

Ajoutez une entrée quand un choix écarte une solution raisonnable. Ne réécrivez pas
une décision abandonnée : marquez-la « remplacée par » et ajoutez la nouvelle.

| Thème | Décisions |
|---|---|
| [Sécurité](#sécurité) | secret partagé, appels ouverts, clients inconnus, TLS, filtre des sorties, Livestatus, `ADD_SIMPLE_POLLER`, droits des fichiers |
| [Protocole et Python](#protocole-et-python) | format des échanges, bascule unique, version de Python, méthode « fork » |
| [Fonctionnement](#fonctionnement) | actions perdues, problèmes bloqués, commandes en double, réglages gardés, répartition des hôtes, pannes et coupures, `conflict_policy`, configuration illisible |
| [Ce qui a été retiré ou gardé](#ce-qui-a-été-retiré-ou-gardé) | anciens modules, découverte, commande `shinken` |
| [Livraison](#livraison) | conteneurs, paquets, signature, numéro de version |
| [Tests et documentation](#tests-et-documentation) | tests ignorés, langue, référence |

Sauf mention contraire, ces décisions datent de décembre 2026.

## Sécurité

### Secret partagé obligatoire entre les daemons

- **Situation.** Qui atteignait le port d'un daemon pouvait lire la configuration,
  mots de passe compris, et faire exécuter des commandes par un poller.
- **Choix.** Chaque requête porte un secret (`X-Shinken-Token`) lu dans un fichier.
  Sans secret, un daemon refuse tout sauf les appels ouverts. En conteneur et par
  paquet, le secret est créé tout seul.
- **Conséquence.** Une installation manuelle doit créer le secret et le copier sur
  chaque machine (`shinken-secret create`). Un fichier désigné mais illisible
  arrête le daemon : mieux vaut un arrêt visible qu'une protection absente.
- **Issue de secours.** `http_allow_unauthenticated=1` accepte les requêtes sans
  secret, avec un avertissement. À n'utiliser que pendant une mise à jour machine
  par machine.

### `/ping`, `/main_loop_age`, `/secret_problem` et `/` restent ouverts

- **Situation.** Un test de santé doit marcher sans connaître le secret.
- **Choix.** Ces quatre appels ne donnent que « le daemon répond », un nombre de
  secondes, et une phrase si le daemon n'a pas de secret utilisable. `get_running_id`
  reste protégé : un mauvais secret se voit ainsi dès la première connexion.
- **Conséquence.** Qui atteint le port sait qu'un daemon tourne, et s'il lui manque un
  secret, rien de plus. Le test de santé n'envoie jamais le secret : un programme qui
  occuperait le port le recevrait.

### Un inconnu ne rend jamais un daemon *unhealthy*

- **Situation.** Quand deux machines n'ont pas le même secret, il faut que quelqu'un le
  dise. Un premier essai le demandait au daemon qui refusait un appel. Mais une machine
  retirée du parc, ou n'importe quel client, pouvait alors le rendre *unhealthy*, et
  Podman ne démarrait plus l'arbiter.
- **Choix.** C'est l'arbiter qui le dit, car ce sont ses propres appels qui sont refusés.
  Son test de santé échoue après 5 minutes. Le daemon qui refuse écrit un avertissement
  et reste sain.
- **Conséquence.** Surveillez aussi le test de santé de l'arbiter. **Remplace** le premier
  essai.

### Un client sans secret n'occupe pas de thread

- **Situation.** Cheroot donne un de ses 16 threads à chaque connexion et garde en mémoire
  ce que le client envoie. Seize connexions muettes arrêtaient donc un daemon.
- **Choix.** `shinken/http_server.py` étend Cheroot : une connexion attend sans thread, et
  le corps d'une requête n'est lu qu'après le contrôle du secret. Changer de serveur a été
  écarté : les échanges marchent, seul ce point manquait.
- **Conséquence.** Ce code utilise l'intérieur de Cheroot, que rien ne garantit. Sa version
  est limitée à 11.1.x. Lancez `test/test_http_strangers.py` avant d'en accepter une autre.

### TLS désactivé par défaut, 1.2 au minimum

- **Situation.** Des certificats fournis par défaut seraient les mêmes partout, donc
  inutiles.
- **Choix.** `use_ssl=0` par défaut. Avec `use_ssl=1`, le certificat est vérifié par
  `ca_cert`, et son nom avec `hard_ssl_name_check=1`. TLS 1.3 seul a été écarté : il
  bloque des systèmes encore en service.
- **Choix.** Pas d'option `tls_verify` : un `ca_cert` vide désactive la vérification,
  avec un avertissement. Un `ca_cert` qui n'existe pas arrête le daemon. Sans ligne
  `ca_cert`, `/etc/shinken/certs/ca.pem` est utilisé.
- **Conséquence.** Sans TLS, le secret et les données passent en clair : le réseau
  des daemons doit rester privé.

### Les sorties de plugins sont filtrées dans les commandes

- **Situation.** La sortie d'un plugin vient d'une machine supervisée. Placée telle
  quelle dans une commande de notification, elle pouvait lancer un programme.
- **Choix.** `illegal_macro_output_chars` vaut par défaut `` ` ~ \ $ & | ' " < > ; ``.
  Le filtre touche les sorties, les données de performance, les auteurs et les
  commentaires. Les macros personnalisées écrites dans vos fichiers ne sont **pas**
  filtrées : `$` et `&` y sont utiles. Celles modifiées par `CHANGE_CUSTOM_*_VAR` le
  sont, car elles viennent de l'extérieur.
- **Conséquence.** Les apostrophes disparaissent des messages. Une valeur vide
  désactive le filtre, avec un avertissement.

### Livestatus accepte les commandes par défaut

- **Situation.** Livestatus n'a pas d'authentification. Thruk s'en sert pour
  acquitter et planifier des downtimes.
- **Choix.** `allow_commands=1` par défaut, mais écoute sur `127.0.0.1`, chaque
  commande tracée, et un avertissement si tout le réseau peut en envoyer.
- **Conséquence.** Pour ouvrir le port à d'autres machines, remplissez
  `allowed_hosts`. Pour un accès en lecture seule, mettez `allow_commands=0`.

### `AuthUser` n'est pas une authentification

- **Situation.** `AuthUser` est écrit par le client, qui peut y mettre n'importe quel
  nom. Thruk ne l'envoie jamais : il filtre lui-même ce qu'il affiche.
- **Choix.** Pas de contrôle des commandes d'après leur auteur : il donnerait une
  fausse sécurité et refuserait des commandes valides, comme les résultats passifs.
  `AuthUser` ne sert qu'à limiter ce qui est affiché.
- **Conséquence.** Les droits se règlent dans Thruk et par l'accès au port.

### `ADD_SIMPLE_POLLER` refusée par défaut

- **Situation.** Cette commande externe ajoute un poller, qui reçoit ensuite les
  commandes de check et leurs mots de passe.
- **Choix.** Refusée, sauf avec `allow_add_simple_poller=1` dans la configuration de
  l'arbiter.
- **Conséquence.** Une installation qui ajoute des pollers automatiquement doit
  activer l'option.

### Fichiers fermés aux autres comptes

- **Situation.** Le `umask` était `27` en décimal au lieu de `027` en octal : journaux
  et état lisibles par tous.
- **Choix.** Fichiers en `0640`, dossiers en `0750`.
- **Conséquence.** Un collecteur de journaux doit être dans le groupe des daemons.

### Refus de tourner en root

- **Situation.** L'option `idontcareaboutsecurity` avait l'effet inverse.
- **Choix.** Un daemon refuse root. `idontcareaboutsecurity=1` l'accepte.
- **Conséquence.** Donnez `user` et `group` dans le fichier `.ini` d'un daemon lancé
  par root.

### Une expression régulière bornée si `regex` est présent

- **Situation.** Le module `re` de Python ne sait pas interrompre une recherche.
- **Choix.** Le paquet `regex`, facultatif, limite une requête Livestatus à 10
  secondes de recherche. Il est dans l'image et dans l'extra `livestatus`.
- **Conséquence.** Sans lui, une requête peut bloquer le module Livestatus. Le module le
  dit dans son journal au démarrage.

## Protocole et Python

### Le format des échanges est gardé

- **Situation.** Le fork `Guillaume001/shinken` a réécrit les échanges avec `PUT` et
  la bibliothèque `requests`.
- **Choix.** `POST`, un champ par argument, base64(zlib(pickle)), avec PycURL. Le
  seul défaut constaté, la limite de 100 Ko, venait du réglage du serveur. Elle est
  de 1 Gio.
- **Conséquence.** Moins de code à revérifier. Libcurl reste nécessaire. Voir le
  [protocole](protocole-inter-daemons.md).

### Tous les daemons sont mis à jour ensemble

- **Situation.** Un pickle de Python 2 ne se relit pas sans risque en Python 3, et les
  échanges ont de nouveaux champs.
- **Choix.** Pas de mélange avec Shinken 2.4 (choix d'octobre 2026). Entre deux
  versions Python 3, un seul mélange a été essayé : une
  [mise à jour machine par machine](../exploitation/06-mise-a-jour-retour-arriere.md#mettre-à-jour-machine-par-machine),
  l'arbiter en dernier.
- **Conséquence.** Une seule bascule. Le [guide de
  migration](../migration-depuis-shinken-master.md) la décrit.

### Python 3.11 au minimum

- **Situation.** Debian 12 fournit Python 3.11. Le fork demande 3.12.
- **Choix.** 3.11 à 3.14, tous essayés par la CI.
- **Conséquence.** Le code n'utilise pas les nouveautés de Python 3.12.

### Python 3.14 garde la méthode « fork »

- **Situation.** Python 3.14 lance les processus autrement (`forkserver`) et veut
  sérialiser des objets qui ne peuvent pas l'être, comme le serveur HTTP.
- **Choix.** `fork` est imposé à l'import de `shinken`, si rien n'a été choisi avant.
- **Conséquence.** Un programme qui importe `shinken` hérite de ce choix sous 3.14.
  Le jour où Python retirera `fork`, les workers et les modules externes seront à
  revoir.

## Fonctionnement

### Quand le résultat d'une action est perdu

- **Situation.** Un reactionner a pris une notification, et son résultat ne revient
  pas : on ne sait pas si le mail est parti.
- **Choix.**
  - Un **worker** meurt : le reactionner le voit. Il signale la notification ou l'event
    handler en échec, sans le relancer. Un check, lui, est relancé une fois : c'est
    sans danger.
  - Le **reactionner** disparaît, ou le **scheduler** redémarre pendant l'envoi :
    personne ne dira plus rien. Le scheduler renvoie la notification après 5 minutes
    (`time_to_orphanage`), même si cette valeur est 0. Une alerte en double vaut mieux
    qu'une alerte perdue.
  - Le reactionner s'arrête **normalement** : il finit d'abord les commandes qu'il a
    prises, pendant 10 secondes au plus. Sinon, chaque redémarrage pourrait envoyer un
    mail en retard, ou deux fois.
- **Conséquence.** Dans le second cas, un mail peut partir deux fois. Un event handler
  aussi, si c'est le reactionner qui a disparu ; il n'est pas gardé au redémarrage du
  scheduler.
- **Écarté.** Reconnaître le résultat après le redémarrage du scheduler : les numéros
  des actions recommencent, le reactionner oublie donc celles d'avant. Sinon le résultat
  d'une action pourrait être pris pour celui d'une autre.
- **Remplace** la première règle, « une notification n'est jamais envoyée deux fois » :
  elle n'était vraie que pour un worker mort.

### Un problème bloqué est notifié d'après un résultat récent

- **Situation.** Un hôte est DOWN, ou en downtime : les problèmes de ses services
  attendent. À la fin, leur dernier résultat date souvent de la panne. Nagios attend le
  résultat suivant, même s'il ne vient jamais.
- **Choix.** Si un check actif est prévu, Shinken attend son résultat, même un jour
  entier, et 30 minutes de plus au plus si le poller est perdu. Si aucun n'est prévu
  (check passif, désactivé, hors de sa période), le problème est notifié après 30 minutes
  sans blocage. Plusieurs blocages courts ne font pas recommencer l'attente d'un message
  déjà dû : le temps sans blocage est additionné.
- **Conséquence.** Un service vérifié une fois par jour, qui reste en panne après son
  hôte, est notifié au check du lendemain. Si son hôte perd souvent un ping, il n'a qu'un
  rappel par jour, même avec un `notification_interval` plus court. En échange, le
  redémarrage d'un serveur ne provoque pas une fausse alerte par service. Voir
  [quand une notification est bloquée](../admin/17-notifications.md#quand-une-notification-est-bloquée).
- **Écarté.** Recommencer l'attente à chaque blocage : avec un hôte qui perd un ping
  toutes les 15 minutes, un service passif n'était plus jamais notifié.
- **Remplace** la première règle, qui notifiait toujours 30 minutes après la fin du
  blocage : un service vérifié rarement donnait une fausse alerte.

### Une commande externe peut être exécutée deux fois

- **Situation.** Si le scheduler meurt après avoir exécuté un lot de commandes mais
  avant de répondre, l'arbiter ne sait pas ce qui a été fait.
- **Choix.** Le lot est renvoyé au scheduler de secours. Perdre un acquittement
  serait pire que le poser deux fois.
- **Conséquence.** Un commentaire ou un downtime peut apparaître en double après une
  panne.

### Les commandes globales survivent à un redémarrage

- **Situation.** `DISABLE_NOTIFICATIONS`, `STOP_EXECUTING_HOST_CHECKS` et les autres
  réglages globaux étaient perdus au premier redémarrage ou rechargement. Un rechargement
  pendant une intervention envoyait donc les alertes que l'on voulait éviter.
- **Choix.** Ils sont gardés, comme dans Nagios (`use_retained_program_state=1` par
  défaut). Le scheduler les rappelle par un avertissement à chaque démarrage.
- **Conséquence.** Une fonction coupée le reste jusqu'à la commande inverse. Voir
  [rétention](../admin/25-retention.md#une-fonction-coupée-pour-toute-la-supervision-le-reste).

### Les commandes externes n'acceptent pas d'arguments de check

- **Situation.** `CHANGE_HOST_CHECK_COMMAND` et les commandes proches reçoivent, dans
  Nagios, une commande avec ses arguments.
- **Choix.** Seul le nom d'une commande déclarée est accepté : des arguments venus de
  l'extérieur finiraient dans un shell.
- **Conséquence.** Déclarez une commande par jeu d'arguments.

### Répartition des hôtes entre schedulers

- **Situation.** L'ancien calcul comptait mal les poids. Celui du projet d'origine
  donnait 0, 149 et 151 hôtes sur trois schedulers égaux.
- **Choix.** Un calcul nouveau : il tient compte des hôtes, des services et des poids,
  et donne toujours le même résultat pour une même configuration.
- **Choix.** Si un scheduler sans secours est arrêté quand l'arbiter redémarre, les autres
  gardent leur part. Avant, un scheduler vivant pouvait recevoir celle du scheduler arrêté
  et perdre la sienne.
- **Conséquence.** Des hôtes changent de scheduler une fois, après la mise à jour. Ils
  perdent leur état si les schedulers n'ont pas le même fichier de rétention.

### Un seul fichier de rétention pour tous les schedulers

- **Situation.** Les schedulers d'une même pile de conteneurs ont le même volume. Chacun
  remplaçait tout le fichier : un arrêt commun perdait l'état des hôtes des autres.
- **Choix.** Le fichier reste commun. Chacun y remplace ses hôtes, sous un verrou, et garde
  ceux des autres. Pour un même hôte, le dernier scheduler à l'avoir reçu l'emporte.
- **Écarté.** Un fichier par scheduler : un secours, ou un scheduler qui reçoit de nouveaux
  hôtes, n'y trouverait pas leur état.
- **Choix.** Un scheduler ne devine pas si les autres ont ce fichier. Un hôte qui a quitté son
  scheduler attend le suivant 1 h 15, puis il est oublié : avec un autre fichier, son état
  serait dépassé, et un ancien acquittement ferait taire un nouveau problème.
- **Conséquence.** Un hôte donné à un scheduler qui ne démarre pas dans ce délai perd son état.
  Les états d'un scheduler absent restent 30 jours si la configuration ne change pas.

### Un scheduler est connu par le numéro de sa configuration

- **Situation.** Le broker, Livestatus et la page d'état rangeaient les hôtes par
  scheduler. Après une bascule ou un rechargement, les hôtes d'un scheduler vivant
  pouvaient disparaître, ou être mêlés à ceux d'un autre.
- **Choix.** Chaque configuration donnée par l'arbiter a un numéro. Le secours qui la
  reprend garde ce numéro : ses hôtes remplacent ceux du scheduler mort.
- **Choix.** Ce numéro change quand un scheduler est ajouté ou retiré. L'arbiter ne s'en sert
  donc pas pour savoir qui a les états de quels hôtes : il note dans
  [`push_flavor`](protocole-inter-daemons.md#travail-et-données) pour quel scheduler il a
  fait la configuration.
- **Choix.** La rétention ne s'en sert pas non plus. La configuration contient le nom du
  scheduler pour lequel elle est faite, `made_for`, et ceux des autres, `scheduler_names`. Le
  fichier de rétention garde le premier pour chaque hôte : le scheduler y reconnaît ce que son
  secours a enregistré, et ce qui vient d'un scheduler retiré ou renommé.
- **Conséquence.** Un module du broker lit ce numéro dans `brok.data['instance_id']`. Voir
  [les broks](ecrire-un-module.md#broks).

### Les hôtes d'un scheduler mort restent visibles

- **Situation.** Un scheduler sans secours s'arrête. Personne ne contrôle plus ses hôtes.
- **Choix.** Livestatus et la page d'état les gardent, avec leur dernier état. Les retirer
  ferait croire qu'ils n'existent pas, et cacherait des problèmes en cours.
- **Conséquence.** Un état affiché peut être vieux. La page d'état et `/healthz` le
  disent, Thruk non : **surveillez les schedulers eux-mêmes**, voir
  [surveiller Shinken](../exploitation/07-surveiller-shinken.md).

### Après une coupure du réseau, un seul état est gardé

- **Situation.** Pendant une coupure entre deux machines, les deux schedulers travaillent.
  Au retour, chacun a son état, ses acquittements et ses downtimes.
- **Choix.** L'arbiter maître garde l'état de son scheduler. Pas de correction dans le code.
- **Écarté.** Reprendre l'état du secours a été essayé avec de vrais daemons : les
  acquittements posés sur la machine d'origine sont perdus, et un secours isolé peut avoir
  vu tout le parc en panne. Réunir les deux états demanderait de choisir pour chaque objet,
  sans savoir lequel a raison.
- **Conséquence.** Ce qui a été posé sur le secours est perdu, sauf si l'administrateur
  [choisit le secours](../exploitation/15-haute-disponibilite.md#coupure-du-réseau-ou-machine-gelée)
  avant de rétablir le réseau.

### Un dossier de configuration illisible est une erreur

- **Situation.** Un dossier que l'arbiter ne pouvait pas lire était ignoré sans un mot. Ses
  hôtes n'étaient plus supervisés, et la vérification disait que tout allait bien.
- **Choix.** Un dossier nommé par `cfg_dir` ou `triggers_dir` donne une erreur. Un
  sous-dossier donne un avertissement : ce peut être le `lost+found` d'un disque.
- **Conséquence.** Une installation qui démarrait peut être refusée. Voir la
  [mise à jour](../exploitation/06-mise-a-jour-retour-arriere.md).

### `conflict_policy=loose` par défaut

- **Situation.** Quand deux objets ont le même nom, Shinken garde le dernier lu.
- **Choix.** Garder ce comportement, avec un avertissement. `strict` en fait une
  erreur.
- **Conséquence.** Une configuration existante continue de démarrer.

## Ce qui a été retiré ou gardé

### Code sans utilisateur retiré

- **Retiré :** export vers shinken.io (service disparu), couche de base de données
  (`shinken.db*`), Pyro5, module `shinken.webui`, scripts `bin/launch_*.sh`, option
  `use_multiprocesses_serializer` (elle arrêtait l'arbiter avec deux royaumes),
  option `--migrate` (elle ne pouvait que planter), InfluxDB et Grafana de `compose.yaml`
  (aucun module ne les remplissait), scripts de `libexec` faits pour le module
  `hot_dependencies`, code pour Windows, Android et Python 2.
- **Règle.** Un nom de `shinken/` n'est retiré que si rien ne l'utilise dans le dépôt, et si un
  module, un trigger ou une interface écrits pour Shinken 2.4 n'ont pas de raison de
  l'appeler. Dans le doute, il est gardé, avec un commentaire (`PY3`, `basestring`…).
- **Suite.** La CI refuse un import ou une variable qui ne sert pas (`ruff`, F401 et F841).
- **Conséquence.** Un module tiers qui importe un de ces noms doit être adapté : la
  [liste](../exploitation/06-mise-a-jour-retour-arriere.md#modules-écrits-pour-une-ancienne-version).

### Découverte gardée

- **Situation.** Le fork l'a retirée. Elle plantait ici dès qu'une règle
  s'appliquait.
- **Choix.** La réparer et filtrer ce qui vient du réseau : elle est documentée et
  utilisée.
- **Conséquence.** `nmap` n'est pas dans l'image : il faut une image dérivée.

### La commande `shinken` n'installe qu'en local

- **Situation.** Elle téléchargeait depuis shinken.io.
- **Choix.** `install --local` et `update --local` seulement. `publish`, `search`,
  `doc-serve` et `doc-compile` répondent par le code 2.

### Modules réunis dans le dépôt

- **Situation.** Le fork publie Livestatus et l'historique dans des dépôts séparés.
- **Choix.** Un seul dépôt, une seule version, des tests communs.
- **Conséquence.** Pas de mise à jour d'un module sans le reste.

## Livraison

### Les conteneurs d'abord, les paquets ensuite

- **Situation.** Beaucoup d'installations de Shinken n'utilisent pas de conteneurs.
- **Choix.** L'image Podman reste la voie principale ; des paquets deb et rpm
  s'ajoutent, avec le Python de la distribution et leurs bibliothèques dans un
  environnement virtuel.
- **Conséquence.** Un paquet vaut pour une seule version de la distribution. EL 8 est
  exclu : son systemd ne connaît pas `Type=exec`.

### Poller et reactionner non isolés du système

- **Situation.** Leurs plugins utilisent `ping`, `sudo` ou la machine locale.
- **Choix.** Seuls l'arbiter, le scheduler, le broker et le receiver sont isolés par
  systemd.
- **Conséquence.** Un réglage facultatif est donné dans
  [packaging/README.md](../../packaging/README.md).

### Pas encore de signature

- **Situation.** Le fork signe ses paquets sans clé (cosign) et publie une preuve
  d'origine. Ici, rien n'est encore publié, et le lieu de publication n'est pas
  choisi.
- **Choix.** Ne pas signer avant de savoir quoi publier et où. Les dépendances sont
  déjà vérifiées par empreinte, et l'image de base désignée par la sienne.
- **Conséquence.** Construisez l'image et les paquets vous-même. À revoir avec la
  première publication.

### Numéro de version non choisi

- **Situation.** Le code dit `2.4.3`, comme une version de 2016 du projet d'origine.
  Il contient pourtant ce que Shinken 2.4.4 avait ajouté. Les étiquettes git `2.4*`
  désignent toutes l'ancien projet en Python 2.
- **Choix.** Reporté : le propriétaire du projet décide. Il faut un numéro que le
  projet d'origine n'a jamais utilisé.
- **Conséquence.** D'ici là, désignez une version par son commit. Voir
  [publier une version](publier-une-version.md).

## Tests et documentation

### Un test ignoré sans raison connue est un échec

- **Situation.** Des suites entières étaient désactivées sans que personne le voie.
- **Choix.** `test/conftest.py` liste les raisons acceptées (`ACCEPTED_SKIPS`).
- **Conséquence.** Une nouvelle raison d'ignorer un test doit être ajoutée à la liste,
  donc relue.

### Documentation en français, référence produite depuis le code

- **Situation.** La documentation d'origine, en anglais, était en partie fausse.
- **Choix.** Une documentation en français. Les pages de `doc/admin/reference/` sont
  produites par `doc/tools/gen_reference.py`.
- **Conséquence.** Ne modifiez pas ces pages à la main.
