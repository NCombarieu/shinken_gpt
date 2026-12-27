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
- annuler un downtime futur pouvait rendre un hôte **muet pour toujours** ; un problème
  confirmé pendant un downtime ou hors période pouvait ne jamais être notifié ;
- quiconque atteignait le port d'un daemon pouvait lire la configuration et faire
  exécuter des commandes ; une machine supervisée pouvait faire exécuter une
  commande au serveur, par la sortie de son plugin ;
- l'arbiter de secours plantait en recevant la configuration.

**Maintenant**, tout cela est corrigé, et chacun de ces points a un test. La suite
complète passe sur Python 3.11 à 3.14 ([chiffres](#chiffres)). Des tests de bout en bout
lancent les vrais daemons : en HTTP, en HTTPS, en haute disponibilité, et avec la perte
d'une machine entière. Shinken s'installe aussi sans conteneur, par paquets deb ou rpm.

**Avant de mettre à jour**, lisez « À LIRE AVANT UNE MISE À JOUR » dans le
[Changelog](../../Changelog) : un secret partagé est obligatoire entre les
daemons, et des erreurs de configuration autrefois ignorées bloquent le démarrage.

**Ce qui n'est pas prouvé ou manque**, par ordre d'importance :

1. la haute disponibilité a été essayée à la main sur deux machines virtuelles Debian 13
   (paquets deb, TLS, rétention sur NFS), pas sur du vrai matériel, ni avec plus de deux
   machines, ni avec les rpm ;
2. le paquet rpm n'a été essayé que sur AlmaLinux 10 ;
3. la charge a été mesurée jusqu'à 1 000 hôtes et 10 000 services, et l'endurance pendant
   deux heures ;
4. les images et les paquets ne sont pas signés ;
5. Livestatus n'a pas d'authentification : l'en-tête `AuthUser` est une simple
   déclaration du client.

## Chiffres

**Les chiffres qui changent sont ici.** Le [bilan](08-bilan-des-deux-projets.md) en répète
une partie. Relevé du 25/12/2026, au commit
`db6247eb2`. Les mesures de durée viennent d'une machine de développement de
quatre processeurs : seul le rapport avant/après compte. Celles qui portent un
astérisque datent du commit `94388b85c` et n'ont pas été refaites.
Pour l'essai de charge, l'ancienne version a eu besoin d'une ligne ajoutée : elle refusait
une configuration de cette taille.

| Sujet | Avant (`66101cc01`) | Après (`db6247eb2`) |
|---|---|---|
| Version annoncée | 2.4.3 | 2.4.3 (à choisir, voir [décisions](../dev/decisions.md)) |
| Python | 3.11 à 3.13 | 3.11 à 3.14 |
| Commits entre les deux | | 853, dont 61 fusions |
| Fichiers modifiés | | 872 (+71 261 / −25 667 lignes) |
| Fichiers de tests (`test/test_*.py`) | 188 | 321 |
| Tests de la suite complète | 829 passés, 7 ignorés (CI de GitHub, Python 3.13) | 3 019 passés, aucun ignoré, sur Python 3.11, 3.12, 3.13 et 3.14 (CI de GitHub) |
| Faux tests, comptés parmi les passés | 164 | 0 |
| Couverture (lignes et branches) | non mesurée | 87 % de `shinken/`, plancher de 80 % dans la CI |
| Étapes de `integration/e2e_smoke.py` | 7 | 8, en HTTP et en HTTPS |
| Contrôles de `integration/e2e_ha.py` | n'existait pas | 13 avec neuf daemons, puis 6 avec dix daemons sur « deux machines », environ 3 min 30 |
| Contrôles de `integration/e2e_broker.py` | n'existait pas | 11, avec six daemons, environ 2 min |
| Contrôles de `integration/e2e_retention.py` | n'existait pas | 17, avec sept daemons dont trois schedulers, environ 2 min 15 |
| Vérification d'une configuration de 1 000 hôtes (`-v`) * | 27,6 s | 5,9 s |
| Idem, 2 000 hôtes * | 100,3 s | 11,7 s |
| Configuration envoyée (1 000 hôtes, 5 000 services) * | 2,3 Mo compressés | 0,4 Mo compressés |
| 1 000 hôtes et 10 000 services, un check par minute avec `/bin/true` (167 par seconde), quatre processeurs partagés | 76 à 118 checks par seconde, 60 s de latence | 168 à 170 checks par seconde, 2,2 s de latence |
| Processeur pour lancer 200 checks rapides * | 0,8 s | 0,1 s |
| Reprise par le scheduler de secours après un arrêt brutal, avec les délais courts de `e2e_ha.py` | | 3,6 à 4,9 s |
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
   code relu. Il y a eu quatre tours, puis des contrôles des seules dernières
   corrections :

   | Tour | Points trouvés | Dont critiques et graves | Dont régressions de ce travail |
   |---|---|---|---|
   | 1 | 95 | 1 critique, 16 graves | 13 : la critique, 4 graves, 8 moyennes ou mineures |
   | 2, sur les corrections du premier | 15 | 2 graves | 8 : les 2 graves, 6 moyennes ou mineures |
   | 3, avec de vrais daemons | 10 | 2 graves | 0 |
   | 4, avec de vrais daemons | 5 | 2 graves | 3 : 1 grave, 2 moyennes |
   | Contrôles des corrections suivantes | 32 | 2 graves | 13 : les 2 graves, 11 moyennes ou mineures |
   | Contrôles des rafales, puis des toutes dernières corrections | 32 | 3 graves | 14 : les 3 graves, 11 moyennes ou mineures |

   **Plusieurs tours ont trouvé des défauts que les corrections avaient ajoutés.** La
   régression critique : quand une machine sur deux tombait, l'autre n'exécutait plus
   aucun check. La plupart des dernières touchaient un seul sujet, le fichier de rétention
   de plusieurs schedulers : la règle a fini par être réécrite, plus simple. Tous les
   points sont corrigés, ou écrits plus bas dans un « Reste ».

   La dernière correction, sur ce même fichier, a été relue par un autre relecteur. Il a
   trouvé une régression : deux schedulers morts, et un secours qui prend la configuration
   de l'un puis de l'autre. Elle est corrigée, avec un test et un essai avec de vrais
   daemons. Une simulation, 150 suites d'événements au hasard par disposition, n'a montré
   que les limites écrites plus bas.

   La lecture des rafales a été réécrite après un de ces contrôles, puis comparée à
   l'ancienne : 1 250 suites d'événements au hasard, avec un reactionner qui s'absente. Aucun
   retour à la normale n'est parti seul. Le seul défaut trouvé est corrigé : un contact
   prévenu par deux reactionners pouvait rester sur « CRITICAL » d'un côté.

   Cette dernière correction a elle-même demandé deux reprises : l'alerte d'un contact retiré
   de la configuration se perdait, puis partait parfois deux fois. La règle finale est la plus
   simple, celle d'avant ce travail : le message déjà prêt part. Elle a été comparée à
   l'ancienne version sur 2 050 suites d'événements au hasard, environ 15 450 messages, avec
   des contacts qui partent, reviennent ou changent de nom : aucun message ne manque.
5. **Essais sur du vrai**, chacun contrôlé par un autre relecteur que son auteur : un vrai
   Thruk et un vrai NagVis, le Python de Debian 12, une machine AlmaLinux 10 avec SELinux
   actif, les quadlets sous un vrai systemd, deux machines avec TLS et NFS, et la charge.
   Ils ont trouvé des défauts graves que les tests ne montraient pas, presque tous anciens :
   le poller qui ne démarrait pas sans root, un serveur NFS muet qui arrêtait tous les
   checks, les états perdus à chaque arrêt sous AppArmor, une journée d'historique perdue
   avec un disque plein, des résultats passifs ignorés.
6. **Endurance** : 2 h, puis 45 min deux fois, avec 1 000 hôtes. 32 rechargements et
   21 arrêts, brutaux pour la plupart. Loin de ces arrêts, aucune notification n'a manqué. Une
   seule était de trop, après un rechargement. Autour d'un arrêt brutal, une notification
   peut manquer ou partir deux fois.

7. **Nettoyage**, une fois le reste fini : huit lecteurs ont cherché le code mort, les textes
   faux et les cas d'usage sans exemple, 213 constats en tout. Cinq autres relecteurs ont
   contrôlé le résultat : 24 points, aucun critique ni grave. Un sixième a contrôlé leurs
   corrections : 6 points de plus, dont deux régressions, aucun critique ni grave. Tous sont
   corrigés, voir [la section qui en parle](#code-mort-configuration-fournie-et-exemple).

Une première revue, du 31/10/2026 (rapports 01 à 05), décrivait un état plus ancien.
Elle reste dans l'historique git : `git show 66101cc01:doc/revue/SYNTHESE.md`.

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
  `/main_loop_age`, `/secret_problem` et la racine `/` restent ouverts. Sans secret, un
  daemon démarre mais refuse tout le reste, et l'écrit au niveau CRITICAL.
- Un client sans le secret ne peut ni bloquer un daemon par des connexions muettes ou
  lentes, ni remplir sa mémoire ou son journal.
- En TLS, le certificat est vérifié avec `ca_cert` ; TLS 1.2 au minimum.
  `deploy/gen-certs.sh` crée l'autorité et les certificats. Un certificat inutilisable et
  une connexion refusée sont expliqués dans le journal.
- Les fichiers sont créés en `0640`, les dossiers en `0750`. Un daemon refuse de
  tourner en root, sauf avec `idontcareaboutsecurity=1`.
- La liste des classes acceptées entre daemons est réduite au nécessaire.

**Preuve.** `test_http_request_size.py`, `test_http_errors.py`,
`test_shared_secret.py`, `test_http_auth.py`, `test_tls_transport.py`,
`test_gen_certs.py`, `test_daemon_user.py`, `test_safe_pickle_whitelist.py`,
`test_fork_start_method.py`, `test_http_strangers.py`, `test_health_of_the_secret.py`, et
`integration/e2e_smoke.py`, avec et sans `--tls`.

**Reste.** Le secret authentifie, il ne chiffre pas : sur un réseau partagé, il
faut aussi TLS. Qui détient le secret peut tout faire. Le TLS entre plusieurs
machines réelles n'a pas été essayé. La protection contre les clients sans secret
s'appuie sur l'intérieur de Cheroot, dont la version est limitée à 11.1.x
([décision](../dev/decisions.md#un-client-sans-secret-noccupe-pas-de-thread)).

## Exécution des checks

**Avant.** Un plugin ou un event handler qui laissait un processus en arrière-plan
bloquait tout le worker, donc tous ses autres checks. Une sortie sans fin
remplissait la mémoire. Une commande vide ou mal écrite tuait le worker, et ses
actions étaient perdues. Un poller marqué `dmz2` recevait les checks de `dmz`.

**Maintenant.**

- Le worker attend la fin de la commande, puis 1 s au plus les dernières lignes de ses
  enfants.
- La sortie gardée est limitée à 1 Mio par flux (ou quatre fois
  `max_plugins_output_length` si c'est plus).
- Une commande impossible à lire donne `UNKNOWN`, sans toucher aux autres.
- Si un worker meurt, un check est relancé une fois. Une notification ou un event
  handler n'est pas relancé : il est signalé en échec.
- Si la machine manque de descripteurs, de processus ou de mémoire, le worker réessaie
  chaque seconde. Après 30 s, le check est `UNKNOWN` et le worker est remplacé.
- Un rechargement donne les nouvelles limites (`max_workers`,
  `max_plugins_output_length`…) aux workers déjà lancés.
- Un daemon s'arrête en quelques secondes, même si un autre ne répond pas. Un poller donne
  d'abord ses derniers résultats.
- Les tags de poller et de reactionner sont comparés exactement.
- Une sortie qui n'est pas en UTF-8 est lue en Windows-1252 : les accents restent.
- Si le noyau tue le processus des files d'attente d'un daemon, ce daemon s'arrête pour
  être relancé. Tout revient en 25 à 33 s. L'arbiter et le scheduler, qui n'en ont pas
  besoin, continuent.
- La mémoire du scheduler est stable après une quinzaine de rechargements
  (`MALLOC_ARENA_MAX=2`, en conteneur et avec les paquets).

**Preuve.** `test_action.py`, `test_satellite_actions.py`,
`test_satellite_http.py`, `test_worker_orphans.py`, `test_garbage_after_fork.py`,
`test_log_after_fork.py`, `test_stop_of_a_satellite.py`, `test_clock_changes.py`.

**Reste.** Un plugin absent donne `CRITICAL` avec `[Errno 2]`, pas `UNKNOWN`,
quand la commande n'a pas besoin d'un shell. Si le reactionner est tué, ou si le
scheduler redémarre pendant l'envoi, une notification peut partir deux fois. Un
reactionner arrêté normalement finit d'abord ses envois, pendant 10 secondes au plus
([décision](../dev/decisions.md#quand-le-résultat-dune-action-est-perdu)).

## Notifications

**Avant.** Un problème confirmé pendant un blocage (période fermée, contact absent,
downtime, hôte DOWN) attendait le rappel suivant, 24 heures plus tard avec les modèles
fournis. Avec `notification_interval 0`, il n'était jamais notifié. La période d'un
contact était comparée à l'heure du dernier check, et non à celle de l'envoi.

**Maintenant.**

- Un blocage retarde une alerte, il ne la fait plus perdre. Hors période, elle part au
  début de la plage suivante. Après une panne de l'hôte ou un downtime, elle attend qu'un
  nouveau résultat confirme le problème, ou 30 minutes sans blocage si aucun check n'est
  prévu ([règle complète](../admin/17-notifications.md#quand-une-notification-est-bloquée)).
- Un service encore en panne après le retour de l'hôte ou du service dont il dépend est
  notifié.
- Le passage de WARNING à CRITICAL est notifié, même avec `notification_interval 0`.
- Le retour à la normale n'est annoncé qu'aux contacts dont le message du problème est parti.

**Preuve.** `test_notification_rules.py`, `test_passive_burst.py`, et
`test_notification_random.py` : des vies d'objets tirées au hasard, comparées à la règle
écrite.

**Reste.** `inherits_parent` d'une dépendance ne vaut que pour les checks, pas pour les
notifications. Un problème notifié à un seul contact est considéré comme notifié : un
autre contact, absent à ce moment, n'a que le rappel suivant. Un problème fini avant l'envoi
de son message reste dans l'historique comme notifié, mais rien n'est envoyé. Un contact
retiré de la configuration reçoit encore le message qui l'attendait ; son remplaçant n'a que
le rappel suivant. Avec deux modules de rétention à la fois, un scheduler qui reprend les
hôtes de deux autres peut envoyer deux fois un message qui attendait.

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
  modifié ce réglage. Ce que les commandes externes ont changé survit à un redémarrage,
  réglages globaux compris ; le scheduler rappelle ces derniers dans son journal.
- `DISABLE_HOST_CHECK` ne remet plus UP un hôte DOWN, et un résultat passif d'hôte avec le
  code 1 le met DOWN, comme dans Nagios.
- `check_external_commands=0` refuse vraiment les commandes.
- `RELOAD_CONFIG` et `RESTART_PROGRAM` ne bloquent plus l'arbiter.
- Un résultat passif reçu juste avant un rechargement ou un arrêt n'est plus perdu.
  Une commande écrite dans `nagios.cmd` juste avant l'arrêt de l'arbiter non plus, même
  dans une rafale de 20 000. Un script qui écrit encore pendant l'arrêt reçoit une erreur, et
  sa ligne coupée n'est pas exécutée.
- Plusieurs résultats passifs du même objet dans la même seconde sont tous lus, ceux des
  hôtes d'abord, avant l'envoi des messages. Une rafale ne vérifie l'hôte qu'une fois.
- `ADD_SIMPLE_POLLER`, qui permettait d'ajouter un poller à distance, est refusée
  par défaut (`allow_add_simple_poller`).
- Avec plusieurs schedulers, effacer un commentaire par son numéro n'efface plus celui
  d'un autre hôte.

**Preuve.** `test_downtime_depth.py`, `test_external_commands_all.py`,
`test_external_commands_robustness.py`, `test_external_commands_nagios.py`,
`test_custom_notifications.py`, `test_receiver_direct_routing.py`,
`test_retention_roundtrip.py`, `test_retention_contacts.py`,
`test_clean_sched_queues.py`, `test_daemon_unrecoverable.py`,
`test_commands_keep_state.py`, `test_modified_attributes.py`,
`test_retention_changes.py`, `test_retention_program.py`,
`test_external_commands_refused.py`, `test_passive_dates.py`,
`test_maintenance_check_failures.py`, `test_other_commands_results.py`,
`test_freshness_log.py`, `test_comment_numbers.py`, `test_conf_of_older_arbiter.py`,
`test_passive_burst.py`, `test_arbiter_commands.py`.

**Reste.**

- Une commande externe peut être exécutée deux fois si le scheduler meurt juste
  après l'avoir exécutée, avant de répondre.
- Un arrêt de l'arbiter pendant qu'il envoie plus de 35 000 commandes d'un coup peut perdre
  celles qui suivent. Leur nombre est dans son journal.
- Un event handler que le reactionner n'a pas encore pris est perdu au rechargement ou au
  redémarrage du scheduler.
- Le résultat d'un check en cours au moment d'un rechargement est perdu ; le suivant vient
  un intervalle plus tard au maximum.
- Les commentaires posés avant la mise à jour gardent leur petit numéro : deux schedulers
  peuvent avoir le même, et l'effacement par numéro touche alors les deux.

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
- `shinken-arbiter -v` nomme les options sans effet, les groupes non déclarés et les tags
  qu'aucun poller ni reactionner n'a.
- Un dossier de configuration illisible n'est plus ignoré : erreur pour celui de `cfg_dir`,
  avertissement pour un sous-dossier.
- `conflict_policy=strict` refuse deux objets du même nom.
  `enable_problem_impacts_states_reprocessing=1` retrouve les problèmes et leurs
  impacts après un redémarrage.
- `shinken-arbiter --dump_conf FICHIER` écrit la configuration résolue en JSON. Le
  fichier contient les mots de passe : seul son propriétaire peut le lire.

**Preuve.** `test_shared_lists.py`, `test_config_loops.py`,
`test_config_errors.py`, `test_config_parsing.py`, `test_unknown_names.py`,
`test_key_ranges.py`, `test_spread_hosts.py`, `test_conflict_policy.py`,
`test_problem_impact_retention.py`, `test_daemon_options.py` (`--dump_conf`),
`test_arbiter_verify.py`, `test_undefined_groups.py`, `test_unknown_commands.py`,
`test_unmanaged_options.py`, `test_dependency_groups.py`, `test_commands_tags.py`.

**Reste.** Un modèle inconnu dans une expression de modèles ne donne pas d'erreur.
Plusieurs directives héritées de Nagios sont acceptées sans effet, comme `status_file` ou
`check_result_path` ([liste](../admin/reference/directives-shinken-cfg.md)). Une clé de
liste `duplicate_foreach` garde l'espace écrit avant la virgule.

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
`test_business_rules_syntax.py`, `test_business_correlator.py`,
`test_business_rule_other_command.py`, `test_triggers.py`, `test_bad_triggers.py`,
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

- Les réponses restent complètes pendant un rechargement, même pour un hôte qui change de
  scheduler, et après un redémarrage du module.
- Les hôtes d'un scheduler en panne et sans secours restent visibles, avec leur dernier
  état connu. **Surveillez donc les schedulers eux-mêmes**
  ([comment](../exploitation/07-surveiller-shinken.md)).
- Les alertes levées pendant un arrêt du broker arrivent dans l'historique à son retour.
- Les valeurs changées par les commandes `CHANGE_*` sont visibles tout de suite.
- Deux commandes envoyées ensemble pour le même hôte ou service sont toutes les deux
  visibles.
- La configuration fournie écoute sur `127.0.0.1`. En conteneur, l'adresse est
  `0.0.0.0` dans le réseau privé et le port n'est publié que sur `127.0.0.1`.
- Chaque commande reçue est tracée au niveau INFO dans `brokerd.log`.
- `allow_commands=0` donne un accès en lecture seule. D'autres options limitent les
  connexions, la taille des requêtes et les attentes.
- La connexion est fermée après la réponse, sauf avec `KeepAlive: on`.
- Un vrai Thruk 3.30 (environ 200 pages et toutes ses commandes) et un vrai NagVis 1.9.47
  fonctionnent, avec 2 000 hôtes et 10 000 services.
- Une base d'historique endommagée est mise de côté (`.corrupt-<date>`).
- Ni un disque plein ni un arrêt brutal pendant l'archivage quotidien ne perdent une
  journée. Le journal du broker dit quand des lignes d'historique sont perdues.

**Preuve.** `test_livestatus_protocol.py`, `test_livestatus_listener.py`,
`test_livestatus_commands.py`, `test_livestatus_reload.py`,
`test_livestatus_queries.py`, `test_livestatus_authuser.py`,
`test_livestatus_wait.py`, `test_logstore_sqlite_robustness.py`, `test_mod_logstore_sqlite.py`,
`test_scheduler_broks.py`, `test_status_broks_order.py`, `test_broker_loop.py`,
`test_livestatus_clients.py`, `test_livestatus_tables.py`, `integration/e2e_broker.py`, et
`integration/thruk-lab.sh`, avec un vrai Thruk.

**Reste.** Pas d'authentification, pas de `Sort` ni d'`Offset`. Sans le paquet
Python `regex` (présent dans l'image, extra `livestatus` ailleurs), une expression
régulière mal choisie peut bloquer le module. Quelques colonnes gardent toujours
leur valeur par défaut, comme `check_options` ou `poller_tag`. Dans Thruk, une page qui
montre 10 000 services dépasse 40 s et son serveur web la coupe : filtrez, ou activez LMD.
Le paquet NagVis de Debian 12 ne fonctionne pas avec son propre PHP : prenez celui de
Debian 13. Les dernières lignes de journal d'un
scheduler qui s'arrête manquent dans l'historique. Avec deux brokers actifs, celles
levées juste après un rechargement ne vont qu'à l'un des deux. Les tables
`servicesbygroup` et `hostsbygroup` sont lentes sur un gros site : 4,4 s pour 20 000
services.

## Arbiter et haute disponibilité

**Avant.** L'arbiter tournait en boucle, sans plus rien superviser, dès que le
broker refusait ses données ; son test de santé restait vert. L'arbiter de secours
plantait en recevant la configuration. Un seul délai dépassé faisait basculer un
scheduler.

**Maintenant.**

- Le scheduler et l'arbiter de secours prennent la main, puis la rendent.
- L'arbiter de secours demande au maître s'il travaille encore avant de prendre la main.
  S'il manque un scheduler, le maître l'appelle aussitôt : le secours n'attend que s'il
  l'entend. Avant, un long tour de boucle du maître suffisait à faire diriger les deux
  arbiters.
- Quand une machine démarre, l'arbiter attend quelques secondes les daemons dont le port
  est encore fermé. Avant, un broker en retard d'une fraction de seconde restait sans
  travail jusqu'au redémarrage de l'arbiter.
- Quand une machine entière ne répond plus, la seconde reprend tout le travail.
- Un daemon mort est essayé toutes les 5 secondes. Un daemon lent ou muet ne bloque plus
  l'arbiter ni le broker.
- Un daemon qui refuse le secret partagé est déclaré mort, et son secours le remplace.
- Un scheduler vivant garde ses hôtes quand l'arbiter redémarre pendant la panne d'un
  autre, quand une machine ne revient pas après un arrêt complet, et quand un scheduler
  est ajouté ou retiré dans un autre realm.
- Plusieurs schedulers peuvent avoir le même fichier de rétention : chacun n'y remplace
  que ses hôtes. Avant, le dernier arrêté effaçait l'état des hôtes des autres. L'état d'un
  hôte qui change de scheduler y attend le nouveau 1 h 15.
- Ce fichier peut être sur NFS. Si le serveur ne répond plus, les checks et les
  notifications continuent. Une horloge fausse sur l'une des machines n'arrête plus les
  checks et ne fait plus perdre d'état.
- Avec `direct_routing 1`, un receiver ne donne plus une commande à un scheduler qui n'a
  pas l'hôte, même pendant un rechargement qui change la répartition.
- Les commandes externes destinées à un scheduler arrêté attendent (10 000 au plus par
  scheduler). À l'arrêt, l'arbiter, le receiver et le broker donnent 5 secondes aux autres
  daemons pour prendre leurs dernières commandes. Le reste est perdu, avec un
  avertissement.

**Preuve.** `integration/e2e_ha.py` lance de vrais daemons et tue ceux qui mènent :
bascule, retour, arbiter de secours, nouvelle configuration, daemon muet, mauvais secret,
arrêt. Puis il gèle une machine sur deux, et vérifie que chaque problème n'est notifié
qu'une fois. Aussi : `test_arbiter_spare.py`, `test_arbiter_loop.py`,
`test_dispatcher_failover.py`, `test_arbiter_commands.py`, `test_two_machines.py`,
`test_main_loop_lock.py`.
`integration/e2e_retention.py` arrête, tue, retire et remet des schedulers qui ont le même
fichier de rétention : aucun acquittement ni downtime n'est perdu. Aussi :
`test_retention_shared.py`.
Deux machines virtuelles Debian 13 ont aussi été essayées à la main, avec les paquets, TLS et
la rétention sur NFS 4.2 : arrêt et mort de chaque daemon, coupure de courant, câble
débranché, machine gelée, serveur NFS arrêté, muet ou plein, horloges décalées, mise à jour
machine par machine et retour arrière.

**Reste.**

- L'essai de la CI se fait sur une seule machine et sans TLS.
- Un scheduler seul dont la rétention est sur NFS n'est pas protégé d'un serveur muet. Un
  scheduler qui démarre pendant une panne du serveur de plus de deux minutes repart sans état.
- Une panne du serveur NFS qui commence pendant un enregistrement bloque le scheduler 3 à
  4 minutes avec un fichier d'une centaine de Mo, et peut laisser un fichier temporaire.
- Un daemon qui ouvre son port plus de 2 à 3 secondes après le début du travail de
  l'arbiter laisse sa place à un secours, en général jusqu'au redémarrage de l'arbiter
  maître.
- Coupure du réseau dans un seul sens entre les deux machines : les deux arbiters peuvent
  se prendre un scheduler l'un à l'autre jusqu'à la réparation. Les checks continuent,
  Livestatus peut être incomplet.
- Un scheduler de secours, ou un scheduler qui reçoit les hôtes d'un autre, ne retrouve
  les acquittements et les downtimes que si tous ont le même fichier de rétention.
- Un hôte donné à un scheduler qui ne démarre pas dans les 1 h 15 perd ses acquittements
  et ses downtimes, même avec un fichier de rétention commun.
- Avec un fichier de rétention par scheduler, un ancien acquittement peut revenir et faire
  taire un nouveau problème. Le guide dit
  [quand supprimer un fichier](../admin/25-retention.md#fichiers-séparés).
- Quand quatre satellites sont muets, une commande écrite dans `nagios.cmd` apparaît dans
  Livestatus après 8 secondes environ (12 au plus dans nos mesures), au lieu de 3. Cela
  dure jusqu'à ce qu'ils soient déclarés morts, environ trois minutes avec les réglages
  fournis.
- Pendant une coupure du réseau entre les deux machines, les deux schedulers travaillent :
  un problème est notifié deux fois. Au retour, l'état d'un seul des deux est gardé, en
  général celui du scheduler d'origine
  ([guide](../exploitation/15-haute-disponibilite.md)).

## Journaux

**Avant.** `--verbose` et `--debug` ne faisaient rien. Après minuit, une partie des
processus écrivait encore dans l'ancien fichier. Activer statsd arrêtait les
daemons. Un fichier PID laissé par un arrêt brutal empêchait de redémarrer.

**Maintenant.** Ces options fonctionnent, `log_backup_count` choisit le nombre de
jours gardés (5 par défaut). Si le changement de fichier de minuit échoue, le journal
continue dans le même fichier. Le broker et le receiver écrivent chaque ligne une seule
fois sur la console. Un poller ou un reactionner dit une fois par minute qu'un scheduler
est arrêté. Un hôte ou un service inconnu est signalé une fois par heure. Un changement de
l'heure du système n'arrête plus le travail des daemons.

Au passage à l'heure d'hiver, chaque journal garde le nom du bon jour. Sur Debian 12, celui
d'une journée entière pouvait être effacé : c'est corrigé, et essayé avec le poller du
paquet.

`shinken-healthcheck` voit aussi un daemon dont la boucle principale est bloquée depuis
180 s, et un daemon sans secret partagé. Celui de l'arbiter échoue quand un autre daemon
refuse son secret depuis 5 minutes.

Shinken n'écrit pas dans ses journaux les mots de passe donnés en argument aux commandes.
La commande complète reste visible au niveau DEBUG.

**Preuve.** `test_log_options.py`, `test_log_rotation.py`, `test_statsd.py`,
`test_pidfile.py`, `test_main_loop_age.py`, `test_logs_without_secrets.py`,
`test_notification_warning.py`, `test_clock_changes.py`, `test_daemonize.py`,
`test_console_log_output.py`, `test_satellite_actions.py`,
`test_external_commands_robustness.py`.

**Reste.** Les fichiers des pollers et des reactionners contiennent maintenant le
niveau INFO : ils grossissent plus vite. Les durées envoyées à statsd sont fausses au
moment où l'heure du système change.

## Modules et découverte

**Avant.** Un module en erreur arrêtait son daemon. Un fichier de rétention illisible
était écrasé : les acquittements étaient perdus. Le module `nagios.cmd` ne
voyait pas que le tube avait été supprimé. La page d'état publiait les macros
personnalisées, donc parfois des mots de passe. `shinken-discovery` plantait dès
qu'une règle s'appliquait.

**Maintenant.** Un module en erreur est relancé seul. La rétention garde une copie
(`.bak`) et met de côté un fichier illisible. La page d'état publie une liste fixe
de champs et écoute sur `127.0.0.1`. Elle oublie les hôtes d'un scheduler retiré, et
prévient quand un scheduler est sans nouvelles depuis 60 secondes. La découverte
fonctionne et filtre ce qu'elle lit sur le réseau. `shinken install --local` et
`shinken update --local` installent un module depuis un dossier ou une archive.

**Preuve.** `test_module_errors.py`, `test_mod_retention_pickle.py`,
`test_mod_named_pipe.py`, `test_mod_status_webui.py`, `test_discovery_run.py`,
`test_cli.py`.

**Reste.** Modules de Shinken 2.4 non portés : `webui`, `graphite`, `mongodb`,
`ws-arbiter`, `nsca`, `simple-log`. `nmap` n'est pas dans l'image. La découverte vSphere
fournie donne son mot de passe dans la ligne de commande ; le script accepte aussi un
fichier (`-f`).

## Conteneurs

**Avant.** Les quadlets étaient refusés ou mal lus selon la version de Podman. Un
rechargement avec une configuration fausse faisait redémarrer l'arbiter en boucle.
Le test de santé ignorait le port et le TLS de la configuration. Rien ne limitait
la mémoire.

**Maintenant.**

- `shinken-reload` vérifie la configuration et essaie le démarrage (secret, TLS, adresse,
  dossiers) avant d'arrêter l'arbiter.
- Les conteneurs repartent au démarrage de la machine (`restart: always` et
  `podman-restart.service`).
- Un fichier illisible dans `etc/` n'arrête plus tous les conteneurs : il est nommé dans le
  journal.
- Les conteneurs sont en lecture seule, limités à 4 Go et 1 024 processus (8 192
  pour le poller et le reactionner). Ces valeurs se règlent dans `.env`.
- L'image de base est désignée par son empreinte, les bibliothèques Python sont
  vérifiées par sha256.
- Le poller démarre avec un Podman sans root. Avant, il ne démarrait jamais.
- Lancés par root sur une machine avec AppArmor, les conteneurs s'arrêtent proprement. Avant,
  chaque arrêt perdait l'état du scheduler.

**Preuve.** `test_quadlets.py`, `test_container_deployment.py`,
`test_container_entrypoint.py`, `test_shinken_reload.py`,
`test_requirements_lock.py`, et deux laboratoires, lancés par la CI :
`integration/podman-lab.sh`, puis `integration/quadlet-lab.sh`, qui installe les quadlets
sur une machine avec systemd et Podman 5.
La pile complète a aussi été essayée à la main sur Debian 13 (Podman 5.4), sans root puis par
root avec AppArmor, et sur AlmaLinux 10 (Podman 6.1) sans root, avec SELinux *enforcing*.

**Reste.** Lancés par root, les conteneurs n'ont pas de profil AppArmor. Ubuntu n'a pas été
essayé en root. Les paquets Debian de l'image ne sont pas figés : deux constructions à des
dates différentes peuvent différer. `shinken-reload` accepte un nouveau port d'arbiter
déjà pris par un autre programme : l'arbiter ne redémarre alors pas.

## Installation native

**Avant.** Rien : ni unités systemd, ni paquets.

**Maintenant.** Un paquet commun et un paquet par daemon, en deb et en rpm, avec les
unités systemd, le compte `shinken` et la création du secret. Voir
[packaging/README.md](../../packaging/README.md).

**Preuve.** `integration/packages-lab.sh` installe les paquets dans un conteneur
avec systemd, lance de vrais checks, met à jour, revient en arrière et supprime.
Passé sur Debian 12, Debian 13 et AlmaLinux 10. `test_packaging.py` contrôle les fichiers.

Le rpm a aussi été essayé sur une vraie machine AlmaLinux 10, avec SELinux en mode
*enforcing* : checks, notification, rechargement et redémarrage complet, sans refus de
SELinux.

**Reste.** AlmaLinux 9 n'est pas essayé. AlmaLinux 8 est impossible (systemd trop ancien).
Le poller et le reactionner ne sont pas isolés du système, à cause des plugins.

## Tests et CI

**Avant.** La CI était verte, mais elle ne voyait pas les pannes décrites plus haut. 164
faux tests, sans contenu, gonflaient le total et quatre suites étaient désactivées sans
bruit. Les tests ne passaient pas la configuration par la sérialisation, comme le fait la production :
plusieurs pannes étaient donc invisibles.

**Maintenant.** La suite donne le même résultat en un processus, dans n'importe quel
ordre. Un test ignoré pour une raison inconnue est un échec. La CI lance les tests
sur quatre versions de Python et avec celui de Debian 12 (3.11.2), `ruff` et `mypy` sur
tout le dépôt, l'image, les quadlets avec un vrai systemd, les paquets, les quatre tests de
bout en bout et un essai avec un vrai Thruk. Elle impose que les tests parcourent 80 % de
`shinken/`, et refuse un import ou une variable qui ne sert pas. Tous ses travaux réussissent
sur GitHub.

## Code mort, configuration fournie et exemple

**Avant.** Le code gardait des restes de Windows, d'Android, de Python 2, de Pyro et d'un
site disparu (shinken.io) : une centaine d'imports et deux cents lignes en commentaire sans
utilité. `compose.yaml` proposait un InfluxDB et un Grafana que rien ne remplissait. Six
scripts de `libexec` servaient un module absent, ou plantaient. Dans `etc/`, des exemples
commentés ne se chargeaient pas une fois décommentés. Aucun exemple ne montrait une
configuration complète.

**Maintenant.**

- Ces restes sont retirés : environ 2 700 lignes de `shinken/`, `modules/`, `bin/` et
  `libexec/`. La règle suivie, et ce qui est gardé pour les modules tiers, sont dans les
  [décisions](../dev/decisions.md#code-sans-utilisateur-retiré).
- Les fichiers de `etc/` ont une seule forme et des commentaires vrais. Aucune valeur par
  défaut n'a changé. Tous leurs exemples se chargent.
- Un [exemple complet](../exemples/README.md), une entreprise fictive sur deux sites, montre
  82 cas d'usage et tous les types d'objets. Un tableau dit où chacun est écrit et expliqué.
- Les défauts trouvés pendant ce nettoyage sont corrigés : `stalking_options` inversé sur les
  hôtes, historique de Livestatus coupé à un « : », `hostextinfo` ignoré avec plusieurs hôtes,
  `$STATUS$` faux pour un hôte qui porte une règle métier, arbiter arrêté par une directive
  inconnue avec un « + », importance d'une panne qui ne redescendait pas à la fin de sa
  modulation.

**Preuve.** Les réponses de Livestatus (677), des configurations chargées (167) et des objets
sérialisés (282) ont été comparés avant et après : aucune différence. L'exemple a tourné avec
de vrais daemons, chacun sur sa propre machine simulée, y compris la perte de la machine
principale. `test_complete_example.py`, `test_shipped_configuration.py`, `test_stalking.py`,
`test_business_rule_host_status.py`, `test_host_extented_info.py`, `test_packaging.py`.
