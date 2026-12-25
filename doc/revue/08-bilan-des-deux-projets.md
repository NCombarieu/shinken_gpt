# Bilan : les deux projets au départ, puis le travail de réunion

**Public :** administrateur qui veut comprendre, en une seule page, ce que valaient les
deux portages de Shinken en Python 3, ce qui a été réuni et où on en est.

- **`shinken_gpt`** : cette version, partie du commit `66101cc01` (21/11/2026), branche
  `modernize/podman-python3`.
- **`Guillaume001`** : le fork `Guillaume001/shinken`, branche `python3`, commit
  `9e174bd37` (22/12/2026).

État au 25/12/2026, commit `26e02cf13`.
Le travail est fini et validé ici. Il reste à l'essayer chez vous : voir
[où on en est](#où-on-en-est).

## En bref

- **Au départ**, `shinken_gpt` était le plus complet : modules, conteneurs, documentation.
  `Guillaume001` était devant sur la sécurité, les paquets et la fidélité au code
  d'origine.
- **Aucun des deux n'était prêt pour la production.** `shinken_gpt` n'arrivait pas à
  envoyer une configuration de plus d'environ 15 hôtes et 150 services. Les deux
  partageaient aussi des défauts graves, hérités de Shinken 2.4.
- **Le travail est parti de `shinken_gpt`.** Les bonnes idées de `Guillaume001` y ont été
  portées une par une, puis les défauts des deux codes ont été corrigés.
- **Ce n'est pas une fusion git des deux branches.** Les échanges entre daemons sont
  incompatibles, et les deux portages ont changé les mêmes fichiers chacun à sa façon.

## 1. État des lieux au départ

Les deux projets partent du même commit de Shinken 2.4, `62039bef9` (26/04/2024).

| | `shinken_gpt` | `Guillaume001` |
|---|---|---|
| Version annoncée | 2.4.3 | 3.0.0rc1 |
| Python | 3.11 à 3.13 | 3.12 à 3.14 |
| Commits depuis Shinken 2.4 | 312 | 130 |
| Origine du portage | ancienne branche `python-3` de 2018-2019, où `master` a été fusionné | `master` porté directement |
| Déploiement | image unique, compose, quadlets Podman | paquets deb et rpm, systemd |
| Modules fournis | Livestatus, historique SQLite, rétention, `nagios.cmd`, page d'état | aucun ; Livestatus et l'historique SQLite dans deux dépôts à part |
| Échanges entre daemons | `POST`, base64, PycURL | `PUT`, données brutes, `requests` |
| Authentification entre daemons | **aucune** | secret partagé obligatoire |
| TLS | possible, mais certificat jamais vérifié | TLS 1.3, certificat vérifié ; désactivé par défaut |
| Dépendances | plages de versions | figées avec empreintes |
| Découverte du réseau | gardée | retirée |
| Documentation | refaite en français | celle d'origine, en anglais, retouchée |
| Tests (Python 3.13) | 829 passés, 7 ignorés, dont 164 faux tests sans contenu | 182 fichiers de tests sur 182 |
| Essai de bout en bout | six daemons, 7 étapes sur 7 | avec un vrai Thruk (non relancé ici) |

### `shinken_gpt` : avantages et inconvénients

| Avantages | Inconvénients |
|---|---|
| Tout est dans un seul dépôt : supervision, Livestatus, historique, rétention, page d'état | Un envoi de plus de 100 Ko entre daemons était refusé : **un parc réel ne démarrait pas** |
| Conteneurs Podman : sans root, configuration en lecture seule | Aucune authentification : qui atteignait un port pouvait lire la configuration et faire exécuter des commandes |
| Python 3.11 accepté, donc Debian 12 | La sortie d'un plugin entrait telle quelle dans les commandes : une machine supervisée pouvait faire exécuter du code au serveur |
| Documentation en français, large et presque toujours exacte | Un plugin qui laissait un processus en arrière-plan bloquait tout un worker |
| Pollers passifs et `notify_by_email.py` fonctionnels | Un module en erreur arrêtait son daemon |
| Fichiers de configuration en latin-1 acceptés | Des corrections de Shinken 2.4 perdues : l'arbiter de secours plantait, `statsd` arrêtait les daemons |
| Découverte du réseau gardée | Aucun daemon ne démarrait avec Python 3.14 |
| CI verte | Ni paquets ni unités systemd |

La CI était verte parce qu'aucun test ne passait par ces chemins : configurations trop
petites, arbiter de secours jamais lancé, et quatre suites de tests ignorées.

### `Guillaume001` : avantages et inconvénients

| Avantages | Inconvénients |
|---|---|
| Secret partagé obligatoire entre daemons | Aucune image de production pour les conteneurs |
| Certificats vérifiés par défaut en TLS | Modules à installer depuis d'autres dépôts ; ni rétention ni page d'état fournies |
| Sorties de plugins filtrées avant d'entrer dans une commande | Ce filtre touche aussi les macros personnalisées : `$USER1$` et les `&` d'une adresse web sont abîmés |
| Paquets deb et rpm (AlmaLinux 8, 9 et 10), signés, avec preuve d'origine | Le broker refuse l'état initial dès qu'une période contient une date, comme `2026-12-25` ou `day 1 - 15` (essayé) |
| Unités systemd | Les échanges avec un poller passif échouent |
| Python 3.14 | `notify_by_email.py` et `notify_by_xmpp.py` ne démarrent pas |
| Dépendances figées avec empreintes | Un fichier de configuration en latin-1 fait échouer la lecture |
| Code plus proche de Shinken 2.4 | Python 3.12 au minimum : pas de Debian 12 |
| Essai automatique avec un vrai Thruk | Commandes de Livestatus refusées par défaut : à activer pour acquitter depuis Thruk |
| Numéro de version distinct | Découverte du réseau retirée |

### Défauts graves présents dans les deux

Ils viennent de Shinken 2.4. Il fallait donc des corrections originales.

| Défaut | Effet |
|---|---|
| Broker qui refuse des données | l'arbiter tourne en boucle et ne supervise plus rien, avec un test de santé vert |
| Période sans horaire valide, comme `none`, pourtant fournie | le scheduler s'arrête |
| Service avec `checkmodulations` | le scheduler s'arrête |
| Downtime futur annulé | au downtime annulé suivant, l'objet ne notifie **plus jamais** |
| Objets d'un même modèle | ils partagent leurs listes : les alertes partent aux mauvais contacts |
| Boucle entre modèles, royaumes ou périodes | la mémoire se remplit, sans message d'erreur |

## 2. Pourquoi partir de `shinken_gpt`

- C'est la version à améliorer, et la seule qui fournisse les modules, les conteneurs et
  la rétention.
- Les points forts de `Guillaume001` (secret, filtre, certificats, paquets) se portent un
  par un. L'inverse aurait demandé de porter les modules, les conteneurs et la
  documentation.
- Le format des échanges de `shinken_gpt` a été gardé. **Les daemons des deux projets ne
  peuvent donc pas dialoguer** : on choisit l'un ou l'autre pour toute l'installation.

## 3. Le travail fait

### Les étapes

1. **Audit des deux codes**, sur neuf thèmes : 272 constats, dont 14 critiques et 67
   graves. 227 ont été reproduits en exécutant le code. Plusieurs constats décrivent parfois
   le même défaut.
2. **Corrections**, avec une règle : une correction, un test qui échoue sans elle. Les
   rares exceptions sont signalées.
3. **Documentation** : état des lieux, comparaison, journal des décisions, guides.
4. **Première revue**, par des relecteurs qui n'avaient pas écrit le code : 95 points, dont
   1 critique et 16 graves. Certains étaient **des régressions causées par ces
   corrections**. Tous ont été traités ; quelques-uns restent des limites documentées.
5. **Deuxième revue**, sur ces nouvelles corrections : 15 points, dont 2 graves, tous
   traités.
6. **Troisième revue**, avec de vrais daemons : aucune régression trouvée, 10 points, dont
   2 graves, presque tous anciens. Tous sont corrigés, sauf un : l'état perdu après une
   coupure du réseau est une limite documentée.
7. **Quatrième revue**, avec de vrais daemons : 5 points, dont 2 graves. Trois étaient des
   régressions de ce travail.
8. **Contrôles des dernières corrections**, jusqu'à ce qu'il ne reste rien de grave :
   32 points, dont 2 graves. Beaucoup touchaient le fichier de rétention de plusieurs
   schedulers. Sa règle a été réécrite, plus simple. Tous les points sont corrigés ou
   documentés.

### Ce qui vient de `Guillaume001`

Une trentaine de commits citent le commit d'origine (`git log --grep 'fork commit'`).

| Repris | Adapté comment |
|---|---|
| Secret partagé entre daemons | créé tout seul en conteneur et par paquet ; vérifié avant de lire la requête |
| Filtre des sorties de plugins | **sans** les macros personnalisées, qu'il abîmait |
| Création et vérification des certificats | TLS 1.2 accepté en plus de 1.3 |
| Python 3.14 | repris |
| Dépendances figées avec empreintes | `requirements.lock` au lieu de `uv.lock` |
| Paquets deb et rpm, un par daemon | compte `shinken`, unités systemd isolées sauf poller et reactionner |
| Réponses illisibles d'un autre daemon, fichier PID resté après un arrêt brutal, triggers | repris |
| Corrections de Livestatus (dépôt `mod-livestatus`) | une partie seulement |

La liste complète, avec les commits, est dans la
[comparaison](07-comparaison-fork-python3.md#ce-qui-a-été-repris-du-fork).

### Ce qui a été refusé

| Refusé | Raison |
|---|---|
| Commandes de Livestatus coupées par défaut | Thruk ne pourrait plus acquitter. `allow_commands=0` existe pour qui le veut |
| Droits selon l'auteur de la commande | l'auteur est déclaré par le client, donc facile à imiter |
| TLS 1.3 seulement | bloque des machines encore en service |
| Python 3.12 au minimum | exclut Debian 12 |
| Échanges en `PUT` avec `requests` | la limite de taille venait du serveur et a été corrigée autrement |
| Daemon déclaré mort après trois tours | une courte pause provoquerait une bascule |

Les autres refus et leurs raisons :
[comparaison](07-comparaison-fork-python3.md#ce-qui-a-été-refusé-et-pourquoi) et
[journal des décisions](../dev/decisions.md).

### Ce qui a été corrigé ou ajouté en plus

- **Alertes** : une alerte bloquée par un downtime ou une période est retardée, plus perdue.
  Les périodes de temps sont recalculées et comparées à un calcul minute par minute.
- **Haute disponibilité** : les daemons de secours prennent la main, puis la rendent.
  Quand une machine sur deux se tait, l'autre fait tout le travail.
- **Rétention** : plusieurs schedulers peuvent avoir le même fichier. Avant, le dernier
  arrêté effaçait les acquittements et les downtimes des autres.
- **Résultats passifs** : une rafale est traitée en entier. Avant, seul le dernier résultat
  d'un service comptait.
- **Livestatus** : les réponses restent complètes pendant un rechargement. Les hôtes d'un
  scheduler en panne restent visibles, avec leur dernier état.
- **Réseau** : un client sans le secret ne peut plus remplir la mémoire ni bloquer un daemon.
- **Réglages faits par commande** : ils survivent à un redémarrage.
- **Rechargement** : `shinken-reload` vérifie que l'arbiter pourra redémarrer avant de
  l'arrêter : configuration, secret partagé, certificats.
- **Configuration** : une erreur nomme l'objet, la directive et le fichier.
- **Installation native** : paquets deb et rpm avec systemd, en plus des conteneurs.
- **Nettoyage** : le code sans utilisateur est retiré, la documentation et `etc/` sont
  corrigés, et un [exemple complet](../exemples/README.md) montre 82 cas d'usage.

Le détail, thème par thème, est dans l'[état des lieux](06-etat-des-lieux.md).

## 4. Avant et après

| Sujet | Au départ (`66101cc01`) | Maintenant (`26e02cf13`) |
|---|---|---|
| Configuration envoyée aux daemons | bloquée au-delà d'environ 100 Ko | jusqu'à 1 Gio par envoi |
| Requête sans secret | acceptée | refusée, sauf quatre pages sans donnée de supervision |
| Python | 3.11 à 3.13 | 3.11 à 3.14 |
| Tests (Python 3.13) | 829 passés, dont 164 faux | 2 964 passés ; même résultat sur 3.11, 3.12 et 3.14 |
| Part de `shinken/` parcourue par les tests | non mesurée | 86 %, plancher de 80 % dans la CI |
| Essais avec de vrais daemons | un scénario | cinq : ensemble (avec ou sans TLS), haute disponibilité, rétention, broker, et un vrai Thruk. Tous sont dans la CI |
| Perte d'une machine sur deux (simulée) | pas de reprise en 90 s | reprise en 30 s environ, une seule notification par problème |
| Vérification de 1 000 hôtes (`shinken-arbiter -v`) | 27,6 s | 5,9 s (mesuré au commit `94388b85c`) |
| 1 000 hôtes et 10 000 services, un check par minute, soit 167 par seconde | 76 à 118 checks par seconde, 60 s de latence | 168 à 170 checks par seconde, 2,2 s de latence |
| Installation | conteneurs | conteneurs, deb, rpm |
| Volume du travail | | 682 commits sans les fusions, 732 fichiers, +66 014 / −20 210 lignes |

Les temps de reprise sont mesurés avec des délais raccourcis. Avec les valeurs fournies,
une reprise est plus longue : voir
[haute disponibilité](../exploitation/15-haute-disponibilite.md).

## Où on en est

**Les défauts critiques et graves trouvés par les revues sont corrigés**, sauf la limite
décrite plus bas. La CI de GitHub a vérifié la version finale. Les lignes marquées d'un
astérisque sont des essais plus longs, faits à la main les 23 et 24/12/2026, avant les
dernières corrections (notifications, rafales de commandes, port de Livestatus) :

| Vérification | Résultat |
|---|---|
| Suite de tests, Python 3.11 à 3.14 | 2 964 passés, aucun ignoré (CI de GitHub) |
| Essais avec de vrais daemons : HTTP, TLS, haute disponibilité, rétention, broker | tous réussis |
| Image, puis les six daemons dans des conteneurs Podman | tous réussis |
| Paquets deb (Debian 12 et 13) et rpm (AlmaLinux 10), sous systemd : installation, checks, mise à jour, suppression | tous réussis |
| Paquets rpm sur une machine virtuelle AlmaLinux 10, SELinux en mode *enforcing* \* | réussi, sans refus de SELinux |
| Un vrai Thruk 3.30 (aussi dans la CI) et un vrai NagVis 1.9.47 \* | toutes les pages essayées, aucune requête refusée |
| Quadlets sous systemd : Debian 13 (sans root, puis root avec AppArmor) et AlmaLinux 10 (SELinux) \* | réussi, après correction de plusieurs défauts |
| Deux machines virtuelles Debian 13 : paquets, TLS, rétention sur NFS, coupures et pannes \* | réussi, après correction de plusieurs défauts |
| Endurance, 1 000 hôtes : 2 h, puis 45 min deux fois, 32 rechargements et 21 arrêts \* | une notification de trop, aucune perdue loin des arrêts |
| CI de GitHub sur la pull request | tous les travaux réussis |

**Avant la production, essayez-la sur une copie de votre configuration.** Commencez par
« À LIRE AVANT UNE MISE À JOUR » dans le [Changelog](../../Changelog), puis suivez le
[guide de mise à jour](../exploitation/06-mise-a-jour-retour-arriere.md). Attendez-vous à
plus d'alertes les premiers jours : des problèmes qui restaient sans message sont
maintenant notifiés.

**Une limite reste, par choix.** Après une coupure du réseau entre deux machines, un seul
des deux états est gardé. Les acquittements et les downtimes posés sur le secours sont
perdus. Pendant la coupure, un problème est notifié deux fois. Le guide dit
[comment garder l'état du secours](../exploitation/15-haute-disponibilite.md#coupure-du-réseau-ou-machine-gelée).

**Avec plusieurs schedulers, donnez-leur le même fichier de rétention.** Avec un fichier
chacun, un ancien acquittement peut revenir et faire taire un nouveau problème
([règles](../admin/25-retention.md#plusieurs-schedulers)).

Les autres limites sont dans l'[état des lieux](06-etat-des-lieux.md).

**Ce que rien ici ne prouve :**

- la haute disponibilité sur du vrai matériel, ou avec plus de deux machines ;
- plus de 1 000 hôtes et 10 000 services, ou plus de deux heures sans arrêt ;
- les paquets rpm ailleurs que sur AlmaLinux 10.

**Où `Guillaume001` reste devant :** les paquets signés, les rpm pour AlmaLinux 8 et 9, et
des listes plus strictes de ce que chaque échange entre daemons peut contenir.

**À décider par le propriétaire du projet :**

- le numéro de version : 2.4.3 est aussi celui d'une version de 2016 du projet d'origine ;
- la signature et la publication des images et des paquets ;
- le moment de fusionner dans `modernize/podman-python3`.
