# Comparaison avec le fork `Guillaume001/shinken`, branche `python3`

**Public :** administrateur ou développeur qui hésite entre les deux versions, ou
qui veut savoir d'où vient une correction.

Les deux projets portent Shinken 2.4 en Python 3 et partent du même commit du
projet d'origine, `62039bef9` (26/04/2024). Ils ont ensuite avancé séparément.

- **Cette version** : état du 25/12/2026, commit `db6247eb2`.
- **Le fork** : branche `python3`, commit `9e174bd37` du 22/12/2026, version
  `3.0.0rc1`, avec ses modules publiés à part : `mod-livestatus` (`678052c`) et
  `mod-logstore-sqlite` (`2bfda04`).

Le fork évolue vite : ce qui est écrit ici vaut pour ces commits. Son code a été
lu, et exécuté pour les points marqués « essayé ». Ses propres tests de bout en
bout n'ont pas été relancés ici, et les résultats de sa CI n'ont pas été consultés.

## En bref

| Votre besoin | Le mieux placé aujourd'hui |
|---|---|
| Thruk vérifié automatiquement de bout en bout | **les deux** : essai avec un vrai Thruk dans la CI |
| Paquets signés, avec preuve d'origine | **le fork** (cosign, SLSA) |
| RHEL et équivalents en version 8 ou 9 | **le fork** : rpm AlmaLinux 8, 9 et 10 dans sa CI |
| Conteneurs Podman, compose, démarrage par quadlets | **cette version** : le fork n'a que des conteneurs d'essai |
| Rétention, Livestatus, historique, `nagios.cmd` et page d'état dans le même dépôt | **cette version** |
| Découverte automatique (`shinken-discovery`) | **cette version** : le fork l'a retirée |
| Python 3.11 (Debian 12) | **cette version** : le fork demande Python 3.12 |
| Haute disponibilité essayée avec de vrais daemons | **cette version**, à chaque envoi de code |
| Documentation en anglais, héritée du projet d'origine | **le fork** |
| Documentation en français, vérifiée avec le code | **cette version** |

**Les daemons des deux versions ne peuvent pas dialoguer** : le format des échanges
diffère. On choisit l'une ou l'autre pour toute l'installation. La configuration
(`define host { ... }`), les plugins et les commandes externes restent les mêmes.

## Différences d'architecture

| Sujet | Cette version | Le fork |
|---|---|---|
| Échange entre daemons | `POST`, un champ par argument : base64(zlib(pickle)) | `PUT` ou `GET`, corps brut : zlib(pickle) |
| Client HTTP | PycURL (demande libcurl) | `requests` (Python pur) |
| Serveur HTTP | Cheroot et Bottle | Cheroot et Bottle |
| Python | 3.11 à 3.14 | 3.12 à 3.14 |
| Dépendances figées | `requirements.lock` avec empreintes | `uv.lock` avec empreintes |
| Déploiement visé | conteneurs Podman, puis paquets | paquets, sans image de production |
| Paquets | deb Debian 12 et 13, rpm AlmaLinux 10 | deb Debian 13, rpm AlmaLinux 8, 9 et 10 |
| Compte des daemons | `shinken` | `nagios` |
| Unités systemd | `Type=exec`, isolées sauf poller et reactionner | `Type=forking`, sans isolation |
| Rotation des journaux | par Shinken | par Shinken et `logrotate` |
| Essais avec de vrais daemons dans la CI | six daemons (HTTP et TLS), haute disponibilité avec la perte d'une machine, rétention commune à plusieurs schedulers, Livestatus et page d'état, supervision avec un vrai Thruk | supervision complète avec un vrai Thruk, sur les paquets rpm |
| Couverture minimale imposée par la CI | 80 % de `shinken/` | aucune |
| Modules fournis | Livestatus, logstore-sqlite, retention-pickle, named-pipe, status-webui | exemples `dummy_*` ; Livestatus et logstore-sqlite dans des dépôts à part |
| `nagios.cmd` | module `named-pipe` | ouvert par l'arbiter lui-même |
| Documentation | français | anglais |

### Sécurité

Les deux projets ont le même principe : un secret partagé dans l'en-tête
`X-Shinken-Token`, obligatoire par défaut, avec l'option `shared_secret_file` et la
même issue de secours `http_allow_unauthenticated`. Ils diffèrent sur ces points :

| Sujet | Cette version | Le fork |
|---|---|---|
| Appels ouverts sans secret | `/ping`, `/main_loop_age`, `/secret_problem`, `/` | `ping`, `get_running_id` |
| TLS | désactivé par défaut ; 1.2 au minimum | désactivé par défaut ; 1.3 seulement |
| Certificat des autres daemons, avec TLS | vérifié par défaut avec `/etc/shinken/certs/ca.pem` ; un `ca_cert` vide l'évite | vérifié par défaut, `tls_verify=0` pour l'éviter |
| Classes acceptées dans un pickle | une liste, valable partout | listes plus courtes selon l'échange ; code accepté seulement dans une configuration authentifiée |
| Commandes de Livestatus | acceptées, tracées (`allow_commands=1`) | refusées par défaut |
| Droit d'envoyer une commande | non contrôlé selon l'auteur | contrôlé selon l'auteur annoncé (`enforce_command_authorization`) |
| Sorties des plugins dans les commandes | filtrées | filtrées, ainsi que les macros personnalisées |

Le fork est plus strict par défaut. Cette version choisit des réglages que Thruk
accepte sans modification. Les raisons sont dans le
[journal des décisions](../dev/decisions.md#sécurité).

## Ce qui a été repris du fork

Chaque commit de cette version qui reprend une idée du fork la cite dans son
message (`git log --grep 'fork commit'`). La plupart ont été adaptés.

| Sujet | Commits du fork |
|---|---|
| Démarrage avec Python 3.14 (méthode « fork ») | `87eeb6bf9` |
| Secret partagé entre daemons | `f07c1393d`, `4621e8c6e`, `a512b7a4e` |
| Filtre des sorties de plugins dans les commandes | `ae8890b05` |
| Certificats : création et vérification | `6d9364107`, `7d5189b4a`, `80549c027`, `b0692ee6b` |
| Pas de redirection suivie entre daemons | `2796c71e5` |
| Accès aux objets de l'arbiter limité et masqué | `c157803d9` |
| Erreurs HTTP écrites dans le journal, pas envoyées au client | `03a7e1337` |
| Réponse illisible d'un autre daemon | `eec4aa1af` |
| Fichiers de diagnostic privés | `7246294ba` |
| Changement du niveau de journal | `9256f35a8` |
| Statistiques calculées seulement en debug | `73458a807` |
| Modules externes et port du daemon | `b7a2c6dca` |
| Fichier PID resté d'un arrêt brutal | `213451079` |
| Triggers | `1034c659d` |
| Retrait de shinken.io | `4ca131632` |
| Commande `shinken` en local | `d62f412d7`, `cc523c2d2`, `690ef147a`, `d9cae30ee` |
| Dépendances figées avec empreintes | `5e1cea9e2` |
| Paquets deb et rpm, découpage par daemon | `1dabbb787`, `f617f0284`, `3e42f572d`, `7ec8ab731`, `10f64cddf` |
| Anciens scripts retirés | `f5ec23e57`, `1bf08f224`, `046bd1a2f`, `6c878a564` |
| Un test du scheduler | `9e174bd37` |
| Livestatus (dépôt `mod-livestatus`) | `94547a1`, `f0d5c34`, `0cb5197`, `2e88ba7`, `b9d93ba`, `f4245d7`, `2901e43`, `e08f01b` |

Deux idées ont été reprises sans leur code : attendre avant de renvoyer une
configuration quand un satellite manque (`4d2dccc0c`), et réessayer plus vite un
daemon mort (`6e31ff012`).

## Ce qui était déjà là

L'audit a contrôlé 132 points dans les deux codes. Les principales corrections du
fork qui n'avaient pas d'équivalent à faire ici :

- le module externe qui se bloquait au démarrage, et l'erreur
  `NameError` lors de la collecte des commandes externes ;
- les lectures de `have_conf` et de `got_conf` ;
- la liste stricte des classes acceptées dans un pickle, issue de Shinken 2.4.4 ;
- le retrait des clés de démonstration, de la page web Bottle et des bibliothèques
  `six` et `imp` ;
- la couche HTTP Cheroot.

## Ce qui a été refusé, et pourquoi

89 changements ont été écartés, venus du fork ou du projet d'origine. Les
principaux pour le fork :

| Changement du fork | Raison du refus |
|---|---|
| Contrôle des commandes selon leur auteur (`b3df9b1ea` et suivants) | l'auteur est déclaré par le client, donc facile à imiter ; Thruk n'en envoie pas sur les commandes ; les résultats passifs non plus : des commandes valides seraient refusées |
| Commandes de Livestatus refusées par défaut | Thruk ne pourrait plus acquitter ni planifier de downtime. L'option existe : `allow_commands=0` |
| Secret dans chaque ligne de commande Livestatus (`0b68724`) | Thruk ne sait pas l'envoyer |
| Filtre appliqué aux macros personnalisées | il retire `$` et `&` de valeurs correctes : adresses web, `$USER1$` |
| TLS 1.3 uniquement | bloque des machines plus anciennes ; TLS 1.2 reste sûr |
| Format `PUT` et client `requests` (`7f24b2472`) | le protocole actuel est gardé ; la limite de taille était un défaut du serveur, corrigé autrement |
| `get_running_id` ouvert sans secret | un mauvais secret n'est vu que plus tard |
| Lecture non bloquante de la sortie des plugins, telle quelle | un seul octet hors UTF-8 fait perdre toute la sortie (essayé) |
| Daemon déclaré mort après trois tours (`6e31ff012`) | une courte pause provoque une bascule |
| Mode « audit » du pickle par variable d'environnement (`de57045db`) | une protection qu'une variable suffit à désactiver |
| Python 3.12 au minimum | Debian 12 a Python 3.11 |
| Retrait de la découverte (`19c48e42a`) | elle fonctionne ici et elle est documentée |
| `logrotate`, `Type=forking`, compte `nagios` | les daemons renouvellent eux-mêmes leurs journaux ; `Type=exec` évite les fichiers PID périmés |
| Documentation d'origine en anglais | en partie périmée, et en double |

Un refus n'est pas un jugement sur le fork : ces choix dépendent de ses propres
priorités, par exemple une sécurité stricte plutôt que Thruk sans réglage.

## Ce que le fork a, et que cette version n'a pas

- **Un essai avec un vrai Thruk**, derrière Apache, dans un conteneur AlmaLinux 9
  avec systemd et les paquets rpm (`tests/e2e`). Ici, Livestatus n'est essayé
  qu'avec des requêtes écrites comme celles de Thruk.
- **Des paquets signés** (cosign, sans clé à garder) et une preuve d'origine SLSA.
- **Des rpm construits et installés par sa CI** sur AlmaLinux 8, 9 et 10. Ici, seul
  AlmaLinux 10 a été essayé.
- **Un choix de classes par échange** dans les pickles : un daemon compromis a moins
  de moyens d'action.
- **Une version distincte** (`3.0.0rc1`), qu'on ne confond pas avec une ancienne
  version de Shinken. Ici, le numéro 2.4.3 est aussi celui d'une version de 2016.
- **Des modules publiés séparément**, avec leur propre version.
- **Un client HTTP sans bibliothèque C** : pas de libcurl à installer.

## Défauts présents dans les deux codes

L'audit a trouvé dans les deux codes des défauts qui viennent, pour la plupart, du
projet d'origine. Ils sont corrigés ici. Au commit indiqué plus haut, le fork les a
encore. « Lu » veut dire vu dans le code, sans l'exécuter :

| Défaut | Où le voir dans le fork |
|---|---|
| L'arbiter tourne en boucle quand un broker refuse ses données (essayé) | `push_broks_to_broker`, `shinken/daemons/arbiterdaemon.py` |
| Des modèles partagent leurs listes entre objets | héritage dans `shinken/objects/item.py` |
| Une période sans horaire valide, comme `none`, arrête le scheduler (essayé) | `shinken/daterange.py` et planification |
| Annuler un downtime futur fausse le compteur (essayé) | `shinken/downtime.py` |
| Avec `notification_interval 0`, un problème confirmé pendant un blocage (downtime, hôte DOWN, période fermée) n'est jamais notifié (lu) | `create_notifications`, `shinken/objects/schedulingitem.py` |
| `DISABLE_HOST_CHECK` termine un check en cours avec un faux résultat (lu) | `disable_active_checks`, `shinken/objects/schedulingitem.py` |
| `check_external_commands=0` ne refuse rien (lu) | l'option n'est que déclarée, dans `shinken/objects/config.py` |

Les corrections correspondantes sont ici, avec leurs tests : voir
l'[état des lieux](06-etat-des-lieux.md). Elles peuvent servir au fork.

## Défauts du fork seulement

Cette version ne les avait pas, même avant décembre 2026 :

| Défaut | Où le voir dans le fork |
|---|---|
| Une valeur `0` ou vide d'un modèle est ignorée (essayé) | `if value:`, `shinken/objects/item.py` |
| Les échanges avec un poller passif échouent (`serialize` et `deserilize` inconnus) | `shinken/scheduler.py` |
| `notify_by_email.py` ne démarre pas en Python 3 (`email.MIMEImage`) | `libexec/notify_by_email.py` |

L'inverse existe aussi : la limite de 100 Ko par envoi et le worker bloqué par un
processus en arrière-plan étaient propres à cette version. Voir le
[bilan des deux projets](08-bilan-des-deux-projets.md).
