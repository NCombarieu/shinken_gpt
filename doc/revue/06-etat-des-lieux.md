# État des lieux : avant et après les corrections de décembre 2026

**Public :** administrateur qui décide d'installer ou de mettre à jour cette
version, et développeur qui reprend le code. Cette page dit ce qui était faux, ce
qui est vrai maintenant, comment c'est prouvé et ce qui reste à faire.

## En un écran

**Avant** (commit `66101cc01`, 21/11/2026), cette version ne pouvait pas remplacer
un Shinken en production :

- au-delà d'environ 15 hôtes et 150 services, la configuration n'arrivait
  **jamais** aux autres daemons ;
- avec Python 3.14, aucun daemon ne démarrait ;
- plusieurs situations ordinaires arrêtaient la supervision : une période sans
  horaire valide (dont `none`, fournie), un service avec `checkmodulations`, un
  broker qui refuse des données, un plugin qui laisse un processus derrière lui ;
- annuler un downtime futur pouvait rendre un hôte **muet pour toujours** ;
- quiconque atteignait le port d'un daemon pouvait lire la configuration et faire
  exécuter des commandes ; une machine supervisée pouvait faire exécuter une
  commande au serveur, par la sortie de son plugin ;
- l'arbiter de secours plantait en recevant la configuration.

**Maintenant**, tout cela est corrigé, et chacun de ces points a un test. La suite
complète passe sur Python 3.11 à 3.14. Des tests de bout en bout lancent les vrais
daemons : en HTTP, en HTTPS et en haute disponibilité. Shinken s'installe aussi
sans conteneur, par paquets deb ou rpm.

**Avant de mettre à jour**, lisez « À LIRE AVANT UNE MISE À JOUR » dans le
[Changelog](../../Changelog) : un secret partagé est obligatoire entre les
daemons, et des erreurs de configuration autrefois ignorées bloquent le démarrage.

**Ce qui n'est pas prouvé ou manque**, par ordre d'importance :

1. aucun essai avec un vrai Thruk ou un vrai NagVis ;
2. aucun essai de plusieurs machines réelles, ni de haute disponibilité en TLS ;
3. le résultat de l'intégration continue (CI) sur GitHub n'a pas été relevé pour ce
   commit ;
4. les quadlets n'ont jamais été démarrés par un vrai systemd, seulement
   vérifiés par le générateur de Podman ;
5. le paquet rpm n'a été construit que sur AlmaLinux 10, avec des outils de
   remplacement ; SELinux en mode *enforcing* n'a pas été essayé ;
6. les images et les paquets ne sont pas signés ;
7. Livestatus n'a pas d'authentification : l'en-tête `AuthUser` est une simple
   déclaration du client.

## Chiffres

**Tous les chiffres qui changent sont ici.** Relevé du 23/12/2026, au commit
`94388b85c`. Les mesures de durée viennent d'une machine de développement de
quatre processeurs : seul le rapport avant/après compte.

| Sujet | Avant (`66101cc01`) | Après (`94388b85c`) |
|---|---|---|
| Version annoncée | 2.4.3 | 2.4.3 (à choisir, voir [décisions](../dev/decisions.md)) |
| Python | 3.11 à 3.13 | 3.11 à 3.14 |
| Commits entre les deux | | 313, dont 14 fusions |
| Fichiers modifiés | | 543 (+32 267 / −15 571 lignes) |
| Fichiers de tests | | 283 |
| Tests de la suite complète | 829 passés, 7 ignorés (CI de GitHub, Python 3.13) | 1 956 passés, 2 ignorés, 0 échec sur chacune des quatre versions de Python |
| Faux tests, comptés parmi les passés | 164 | 0 |
| Couverture (lignes et branches) | non mesurée | 77 % |
| Étapes de `integration/e2e_smoke.py` | 7 | 8, en HTTP et en HTTPS |
| Contrôles de `integration/e2e_ha.py` | n'existait pas | 11, avec neuf daemons, environ 2 min |
| Vérification d'une configuration de 1 000 hôtes (`-v`) | 27,6 s | 5,9 s |
| Idem, 2 000 hôtes | 100,3 s | 11,7 s |
| Configuration envoyée (1 000 hôtes, 5 000 services) | 2,3 Mo compressés | 0,4 Mo compressés |
| Processeur pour lancer 200 checks rapides | 0,8 s | 0,1 s |
| Reprise par le scheduler de secours après un arrêt brutal | | 3,7 à 4,9 s |
| Bottle / Cheroot / PycURL | | ≥ 0.13.4 / ≥ 11.1.2 / ≥ 7.45.2, figés dans `requirements.lock` |

## Méthode

1. **Audit.** Deux codes ont été lus et exécutés : cette branche, et le fork
   `Guillaume001/shinken`, branche `python3`
   ([comparaison](07-comparaison-fork-python3.md)). Le projet d'origine
   (`62039bef9`) a servi de référence. Neuf thèmes : cœur, sécurité, suivi du
   projet d'origine, configuration, fonctionnement des daemons, modules,
   exploitation, tests, documentation.
2. **272 constats** : 14 critiques, 67 graves, 135 moyens, 56 mineurs. 227 ont été
   reproduits en exécutant le code, 45 viennent de la lecture seule. 132 points ont
   été contrôlés et trouvés corrects ; 89 changements ont été écartés, avec leur
   raison.
3. **Corrections.** Règle suivie : une correction, un test qui échoue sans elle.
   237 constats sont corrigés, 17 le sont en partie (leur reste est indiqué plus
   bas), 4 étaient déjà réglés. Les 14 derniers portaient sur la documentation.
   Vingt défauts trouvés en cours de route ont aussi été traités.
4. **Revues croisées** du résultat, par des relecteurs qui n'avaient pas écrit le
   code relu.

Les rapports 01 à 05 et la [synthèse du 31/10/2026](SYNTHESE.md) décrivent un état
plus ancien. Ils ne sont plus à jour.

Dans la suite, « Preuve » cite les fichiers de `test/`. Pour en lancer un :

```bash
cd test && python -m pytest -q test_downtime_depth.py
```

## Échanges entre daemons

**Avant.** Le serveur HTTP refusait tout envoi de plus de 100 Ko : la supervision
d'un parc réel ne démarrait pas, sans message clair. Aucune authentification. Le
certificat des autres daemons n'était jamais vérifié, même avec `ca_cert`. Les
erreurs des appels ne laissaient aucune trace. La protection contre l'exécution en
root était inversée. Les journaux et fichiers d'état étaient lisibles par tous les
comptes de la machine.

**Maintenant.**

- La limite est de 1 Gio ; un refus est écrit dans le journal.
- Un daemon ne répond qu'aux requêtes qui portent le
  [secret partagé](../exploitation/09-securite.md). Seuls `/ping`,
  `/main_loop_age` et la racine `/` restent ouverts. Sans secret, un daemon démarre mais
  refuse tout le reste, et l'écrit au niveau CRITICAL.
- En TLS, le certificat est vérifié avec `ca_cert` ; TLS 1.2 au minimum.
  `deploy/gen-certs.sh` crée l'autorité et les certificats.
- Les fichiers sont créés en `0640`, les dossiers en `0750`. Un daemon refuse de
  tourner en root, sauf avec `idontcareaboutsecurity=1`.
- La liste des classes acceptées entre daemons est réduite au nécessaire.

**Preuve.** `test_http_request_size.py`, `test_http_errors.py`,
`test_shared_secret.py`, `test_http_auth.py`, `test_tls_transport.py`,
`test_gen_certs.py`, `test_daemon_user.py`, `test_safe_pickle_whitelist.py`,
`test_fork_start_method.py`, et `integration/e2e_smoke.py`, avec et sans `--tls`.

**Reste.** Le secret authentifie, il ne chiffre pas : sur un réseau partagé, il
faut aussi TLS. Qui détient le secret peut tout faire. Le TLS entre plusieurs
machines réelles n'a pas été essayé.

## Exécution des checks

**Avant.** Un plugin ou un event handler qui laissait un processus en arrière-plan
bloquait tout le worker, donc tous ses autres checks. Une sortie sans fin
remplissait la mémoire. Une commande vide ou mal écrite tuait le worker, et ses
actions étaient perdues. Un poller marqué `dmz2` recevait les checks de `dmz`.

**Maintenant.**

- Le worker n'attend plus que la fin de la commande, pas celle de ses enfants.
- La sortie gardée est limitée à 1 Mio par flux (ou quatre fois
  `max_plugins_output_length` si c'est plus).
- Une commande impossible à lire donne `UNKNOWN`, sans toucher aux autres.
- Si un worker meurt, un check est relancé une fois. Une notification ou un event
  handler n'est **jamais** exécuté deux fois : il est signalé en échec.
- Les tags de poller et de reactionner sont comparés exactement.
- Une sortie qui n'est pas en UTF-8 est lue en Windows-1252 : les accents restent.

**Preuve.** `test_action.py`, `test_satellite_actions.py`,
`test_satellite_http.py`, `test_worker_orphans.py`.

**Reste.** Un plugin absent donne `CRITICAL` avec `[Errno 2]`, pas `UNKNOWN`,
quand la commande n'a pas besoin d'un shell.

## Planification et commandes externes

**Avant.** Annuler un downtime qui n'avait pas commencé rendait le compteur de
downtimes négatif ; le downtime suivant rendait l'objet muet pour toujours. Une
commande externe mal formée arrêtait l'arbiter ou faisait perdre les suivantes.
Sept commandes échouaient toujours, seize ne faisaient rien, sans le dire. Un
réglage d'hôte changé dans la configuration était écrasé par la rétention.

**Maintenant.**

- Le compteur est juste ; une valeur négative déjà enregistrée est réparée au
  redémarrage.
- Une commande invalide est ignorée avec un avertissement, les autres passent.
- Les commandes de Nagios absentes sont écrites, dont les notifications
  personnalisées et les downtimes propagés aux hôtes enfants. Cinq restent sans
  effet et le disent dans le journal (« is not supported ») : `PROCESS_FILE`,
  `READ_STATE_INFORMATION`, `SHUTDOWN_PROGRAM` et
  `ENABLE_`/`DISABLE_FAILURE_PREDICTION`.
- La configuration gagne sur la rétention, sauf si une commande externe avait
  modifié ce réglage.
- `ADD_SIMPLE_POLLER`, qui permettait d'ajouter un poller à distance, est refusée
  par défaut (`allow_add_simple_poller`).

**Preuve.** `test_downtime_depth.py`, `test_external_commands_all.py`,
`test_external_commands_robustness.py`, `test_external_commands_nagios.py`,
`test_custom_notifications.py`, `test_receiver_direct_routing.py`,
`test_retention_roundtrip.py`, `test_retention_contacts.py`,
`test_clean_sched_queues.py`, `test_daemon_unrecoverable.py`.

**Reste.**

- Une commande externe peut être exécutée deux fois si le scheduler meurt juste
  après l'avoir exécutée, avant de répondre.
- Ce que des commandes externes ont changé sur un hôte ou un service (variables
  personnalisées, commande, intervalles, `check_period`) est perdu au redémarrage
  du scheduler. Les notifications et les checks activés ou désactivés sont gardés.
- Pendant `RESTART_PROGRAM` et `RELOAD_CONFIG`, l'arbiter attend la fin de la
  commande, 900 s au plus.
- `check_external_commands=0` ne bloque rien.

## Périodes de temps

**Avant.** Une période sans horaire valide arrêtait le scheduler. Le 1er mai et le
1er novembre n'étaient pas fériés dans la configuration fournie. Les dates sans
année devenaient fausses après le Nouvel An, jusqu'au redémarrage. Des exclusions
et les intervalles (`/ 7`) étaient ignorés.

**Maintenant.** Le calcul est réécrit et comparé à un calcul minute par minute, sur
des changements d'heure et d'année. Un objet dont la période n'a aucun horaire dans
l'année n'est pas planifié, et le journal le dit : « no valid time within a year in
the period ». Une heure impossible (`22:00-06:00`, `25:00`) est une erreur de
configuration qui nomme la période. `exclude` est hérité des modèles.

**Preuve.** `test_timeperiods_search.py`, `test_daterange_recurring.py`,
`test_timeperiod_config.py`, `test_timeperiod_inheritance.py`,
`test_timeperiod_never_valid.py`, `test_maintenance_period.py`.

**Reste.** Contrairement à Nagios, une date précise n'a pas priorité sur un jour de
la semaine : utilisez `exclude`. Une période inconnue dans `exclude` n'est qu'un
avertissement.

## Configuration

**Avant.** Les objets d'un même modèle partageaient leurs listes : un contact
ajouté à l'un arrivait chez les autres. Une boucle entre modèles prenait toute la
mémoire. Beaucoup d'erreurs étaient tues, ou donnaient une trace Python.

**Maintenant.**

- Chaque objet a ses propres listes. Le chargement est bien plus rapide.
- Une erreur nomme l'objet, la directive et le fichier ; les boucles sont vues.
- Les hôtes sont répartis entre les schedulers selon leur charge et leur poids,
  toujours de la même façon.
- `conflict_policy=strict` refuse deux objets du même nom.
  `enable_problem_impacts_states_reprocessing=1` retrouve les problèmes et leurs
  impacts après un redémarrage.
- `shinken-arbiter --dump_conf FICHIER` écrit la configuration résolue en JSON. Le
  fichier contient les mots de passe : seul son propriétaire peut le lire.

**Preuve.** `test_shared_lists.py`, `test_config_loops.py`,
`test_config_errors.py`, `test_config_parsing.py`, `test_unknown_names.py`,
`test_key_ranges.py`, `test_spread_hosts.py`, `test_conflict_policy.py`,
`test_problem_impact_retention.py`, `test_daemon_options.py` (`--dump_conf`).

**Reste.** Un module défini sans `module_type` est accepté sans message. Un modèle
inconnu dans une expression de modèles ne donne pas d'erreur. Plusieurs directives
héritées de Nagios sont acceptées sans effet, comme `check_external_commands` ou
`pack_distribution_file`.

## Macros et règles métier

**Avant.** La sortie d'un plugin était insérée telle quelle dans les commandes de
notification : une machine supervisée pouvait faire exécuter une commande au
serveur. `!hôte` donnait un résultat faux. Une règle mal écrite plantait, ou
restait silencieuse. Un service avec `checkmodulations` arrêtait le scheduler.

**Maintenant.**

- Les sorties, les données de performance, les auteurs et les commentaires perdent
  les caractères `` ` ~ \ $ & | ' " < > ; `` avant d'entrer dans une commande
  (`illegal_macro_output_chars`). Conséquence visible : les apostrophes
  disparaissent des mails.
- Une macro écrite dans une sortie n'est jamais résolue.
- Une règle métier mal écrite est une erreur de configuration.
- Les triggers, `checkmodulations`, `$HOSTADDRESS0$` à `$HOSTADDRESS31$` et
  l'envoi de mail (`-S hôte:port`) fonctionnent.

**Preuve.** `test_notif_macros.py`, `test_macroresolver.py`,
`test_business_rules_syntax.py`, `test_business_correlator.py`, `test_triggers.py`,
`test_checkmodulations.py`, `test_notify_by_email.py`.

**Reste.** Les variables d'environnement `NAGIOS_*` gardent la valeur brute : un
script doit les mettre entre guillemets. Les macros personnalisées écrites dans vos
fichiers ne sont pas filtrées.

## Livestatus et historique

**Avant.** Pendant un rechargement, les réponses étaient incomplètes. Une ligne
Unicode dans un commentaire permettait d'injecter une commande externe. Le module
cessait d'écouter pour toujours s'il manquait de descripteurs. Les réponses avec
accents étaient coupées. `Stats: avg` donnait la somme. Le socket Unix était ouvert
à tous les comptes.

**Maintenant.**

- Les réponses restent complètes pendant un rechargement.
- La configuration fournie écoute sur `127.0.0.1`. En conteneur, l'adresse est
  `0.0.0.0` dans le réseau privé et le port n'est publié que sur `127.0.0.1`.
- Chaque commande reçue est tracée au niveau INFO dans `brokerd.log`.
- `allow_commands=0` donne un accès en lecture seule. D'autres options limitent les
  connexions, la taille des requêtes et les attentes.
- La connexion est fermée après la réponse, sauf avec `KeepAlive: on`.
- Une base d'historique endommagée est mise de côté (`.corrupt-<date>`).

**Preuve.** `test_livestatus_protocol.py`, `test_livestatus_listener.py`,
`test_livestatus_commands.py`, `test_livestatus_reload.py`,
`test_livestatus_queries.py`, `test_livestatus_authuser.py`,
`test_livestatus_wait.py`, `test_logstore_sqlite_robustness.py`.

**Reste.** Pas d'authentification, pas de `Sort` ni d'`Offset`. Sans le paquet
Python `regex` (présent dans l'image, extra `livestatus` ailleurs), une expression
régulière mal choisie peut bloquer le module. Quelques colonnes gardent toujours
leur valeur par défaut, comme `check_options` ou `poller_tag`.

## Arbiter et haute disponibilité

**Avant.** L'arbiter tournait en boucle, sans plus rien superviser, dès que le
broker refusait ses données ; son test de santé restait vert. L'arbiter de secours
plantait en recevant la configuration. Un seul délai dépassé faisait basculer un
scheduler.

**Maintenant.** Le scheduler et l'arbiter de secours prennent la main, puis la
rendent. Un daemon mort est essayé toutes les 5 secondes. Les commandes externes
destinées à un scheduler arrêté attendent (10 000 au plus par scheduler). Un daemon
lent ne bloque plus l'arbiter.

**Preuve.** `integration/e2e_ha.py` lance neuf vrais daemons et tue ceux qui
mènent : bascule, retour, arbiter de secours, nouvelle configuration, daemon muet,
arrêt. Aussi : `test_arbiter_spare.py`, `test_arbiter_loop.py`,
`test_dispatcher_failover.py`, `test_arbiter_commands.py`.

**Reste.** L'essai se fait sur une seule machine et sans TLS ; il n'est pas dans la
CI. Le scheduler de secours ne retrouve les acquittements et les downtimes que si
les deux machines partagent le fichier de rétention. Les commandes en attente sont
perdues si l'arbiter s'arrête.

## Journaux

**Avant.** `--verbose` et `--debug` ne faisaient rien. Après minuit, une partie des
processus écrivait encore dans l'ancien fichier. Activer statsd arrêtait les
daemons. Un fichier PID laissé par un arrêt brutal empêchait de redémarrer.

**Maintenant.** Ces options fonctionnent, `log_backup_count` choisit le nombre de
jours gardés (5 par défaut). `shinken-healthcheck` voit aussi un daemon dont la
boucle principale est bloquée depuis 180 s. Aucun mot de passe n'est écrit dans les
journaux ; la commande complète reste visible au niveau DEBUG.

**Preuve.** `test_log_options.py`, `test_log_rotation.py`, `test_statsd.py`,
`test_pidfile.py`, `test_main_loop_age.py`, `test_logs_without_secrets.py`.

**Reste.** Les fichiers des pollers et des reactionners contiennent maintenant le
niveau INFO : ils grossissent plus vite.

## Modules et découverte

**Avant.** Un module en erreur arrêtait son daemon. Un fichier de rétention illisible
était écrasé : les acquittements étaient perdus. Le module `nagios.cmd` ne
voyait pas que le tube avait été supprimé. La page d'état publiait les macros
personnalisées, donc parfois des mots de passe. `shinken-discovery` plantait dès
qu'une règle s'appliquait.

**Maintenant.** Un module en erreur est relancé seul. La rétention garde une copie
(`.bak`) et met de côté un fichier illisible. La page d'état publie une liste fixe
de champs et écoute sur `127.0.0.1`. La découverte fonctionne et filtre ce qu'elle
lit sur le réseau. `shinken install --local` et `shinken update --local` installent
un module depuis un dossier ou une archive.

**Preuve.** `test_module_errors.py`, `test_mod_retention_pickle.py`,
`test_mod_named_pipe.py`, `test_mod_status_webui.py`, `test_discovery_run.py`,
`test_cli.py`.

**Reste.** Modules de Shinken 2.4 non portés : `webui`, `graphite`, `mongodb`,
`ws-arbiter`, `nsca`, `simple-log`. `nmap` n'est pas dans l'image. Sur la page
d'état, les hôtes supprimés **en même temps** que leur scheduler restent affichés
jusqu'au redémarrage du broker.

## Conteneurs

**Avant.** Les quadlets étaient refusés ou mal lus selon la version de Podman. Un
rechargement avec une configuration fausse faisait redémarrer l'arbiter en boucle.
Le test de santé ignorait le port et le TLS de la configuration. Rien ne limitait
la mémoire.

**Maintenant.**

- `shinken-reload` vérifie la configuration avant d'arrêter l'arbiter.
- Les conteneurs sont en lecture seule, limités à 4 Go et 1 024 processus (8 192
  pour le poller et le reactionner). Ces valeurs se règlent dans `.env`.
- L'image de base est désignée par son empreinte, les bibliothèques Python sont
  vérifiées par sha256.

**Preuve.** `test_quadlets.py`, `test_container_deployment.py`,
`test_container_entrypoint.py`, `test_shinken_reload.py`,
`test_requirements_lock.py`, et `integration/podman-lab.sh`.

**Reste.** Quadlets jamais démarrés par un vrai systemd. SELinux *enforcing* non
essayé. Les paquets Debian de l'image ne sont pas figés : deux constructions à des
dates différentes peuvent différer.

## Installation native

**Avant.** Rien : ni unités systemd, ni paquets.

**Maintenant.** Un paquet commun et un paquet par daemon, en deb et en rpm, avec les
unités systemd, le compte `shinken` et la création du secret. Voir
[packaging/README.md](../../packaging/README.md).

**Preuve.** `integration/packages-lab.sh` installe les paquets dans un conteneur
avec systemd, lance de vrais checks, met à jour, revient en arrière et supprime.
Passé sur Debian 12 et 13. `test_packaging.py` contrôle les fichiers.

**Reste.** Le rpm n'a été construit et installé que sur AlmaLinux 10, avec des
substituts de `rpmbuild` et des paquets EPEL, faute d'accès à leur miroir.
AlmaLinux 9 n'est pas essayé. AlmaLinux 8 est impossible (systemd trop ancien). Le
poller et le reactionner ne sont pas isolés du système, à cause des plugins.

## Tests et CI

**Avant.** La CI était verte, mais elle ne voyait pas les pannes décrites plus haut. 164
faux tests, sans contenu, gonflaient le total et quatre suites étaient désactivées sans
bruit. Les tests ne
passaient pas la configuration par la sérialisation, comme le fait la production :
plusieurs pannes étaient donc invisibles.

**Maintenant.** La suite donne le même résultat en un processus, dans n'importe quel
ordre. Un test ignoré pour une raison inconnue est un échec. La CI lance les tests
sur quatre versions de Python, `ruff` et `mypy` sur tout le dépôt, l'image, les
quadlets, les paquets et les tests de bout en bout.

**Reste.** `integration/e2e_ha.py` n'est pas dans la CI, aucun seuil de couverture
n'est imposé, et le résultat de la CI sur GitHub n'a pas été relevé.
