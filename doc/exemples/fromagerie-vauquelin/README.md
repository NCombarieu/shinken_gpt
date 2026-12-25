# Fromagerie Vauquelin : une configuration complète

**Public :** administrateur de la supervision, tous niveaux. Une entreprise fictive, supervisée
avec presque toutes les fonctions de Shinken. On peut la lire de haut en bas, ou y copier un bloc.

- **Lyon, siège** : la boutique en ligne (trois frontaux, une base), l'ERP, la paie, une recette.
- **Annecy, usine** : l'atelier et les caves. L'usine doit rester supervisée quand la liaison avec
  Lyon tombe.
- **DMZ et extérieur** : un relais de messagerie, une API, les sondes des camions.

Les commandes, les modèles et les périodes sont ceux de [`etc/`](../../../etc/README.md), lus à leur
place : rien n'est recopié. Les adresses et les noms sont réservés à la documentation (RFC 5737 et
2606), les contacts sont des rôles, et aucun mot de passe n'est ici.

## Vérifier l'exemple

Depuis la racine du dépôt, avec l'image :

```bash
podman run --rm -v "$PWD":/depot:ro localhost/shinken:latest \
    check -n arbiter-lyon -c /depot/doc/exemples/fromagerie-vauquelin/shinken.cfg
```

La fin attendue est `Things look okay - No serious problems were detected during the pre-flight
check`, sans aucun avertissement.

`-n` donne le nom de l'arbiter. Sur les vraies machines, chacun se reconnaît à son `host_name`.

Avec les paquets deb ou rpm, l'exemple n'est pas installé : prenez-le dans les sources de la même
version. Les chemins de l'image sont corrigés par un second fichier :

```bash
echo 'modules_dir=/usr/lib/shinken/modules' > /tmp/paquets.cfg
shinken-arbiter -v -n arbiter-lyon -c doc/exemples/fromagerie-vauquelin/shinken.cfg -c /tmp/paquets.cfg
```

Si `etc/` est ailleurs, changez les lignes `cfg_dir=../../../etc/...` de `shinken.cfg` et de
`decouverte/discovery.cfg`. Pour une copie de tout l'exemple dans `/etc/shinken/vauquelin/` :

```bash
cd /etc/shinken/vauquelin
sed -i -E 's#(\.\./)+etc/#/etc/shinken/#' shinken.cfg decouverte/discovery.cfg
```

## En partir pour une vraie installation

Ne copiez pas tout : l'exemple montre tous les types d'objets, et votre entreprise n'en a pas
besoin.

1. Partez de `etc/`, qui marche avec une machine :
   [démarrage rapide](../../admin/01-demarrage-rapide.md). Ajoutez vos hôtes à partir des fichiers
   `50`, `55`, `60` et `70`.
2. Prenez les autres blocs un par un, quand le besoin vient. Le tableau ci-dessous dit où ils sont.
   Après chacun, vérifiez avec `shinken-arbiter -v`, puis rechargez avec `shinken-reload`.
3. Remplacez les noms, les adresses et les e-mails : `grep -rnE 'example\.org|192\.0\.2|198\.51|203\.0' .`
4. Mettez les secrets à leur place, jamais dans ces fichiers :

   | Secret | Où |
   |---|---|
   | compte MySQL, communauté SNMP, compte SSH, relais de messagerie | `etc/resource.d/*.cfg` |
   | clé SSH de la supervision | `etc/ssh_keys/`, voir la [recette SSH](../../admin/recettes/linux-ssh.md) |
   | certificats des daemons, jeton de l'outil de tickets | `etc/certs/`, voir [sa page](../../../etc/certs/README.md) |
   | secret partagé des daemons | `shinken-secret create`, voir [sécurité](../../exploitation/09-securite.md#secret-partagé) |

5. Copiez les scripts dont vous avez besoin de `scripts/` dans `plugins-local/`
   (`$LOCALPLUGINSDIR$`), sur les machines des pollers et des reactionners.
6. Avec plusieurs machines, créez les certificats avec **toutes** les adresses écrites dans
   `address` et dans `satellitemap` :

   ```bash
   deploy/gen-certs.sh 192.0.2.5 192.0.2.6 192.0.2.7 192.0.2.8 192.0.2.9 192.0.2.10 \
       198.51.100.5 198.51.100.6 203.0.113.11 203.0.113.131
   ```

   Mettez ensuite `use_ssl=1` dans chaque `etc/daemons/*.ini`, puis lancez
   `shinken-arbiter --try-start -v` : contrairement à `-v` seul, il trouve un certificat absent.
   Avec une seule machine, mettez `use_ssl=0`.

## Tous les cas d'usage

Ouvrez le fichier et cherchez le mot : le commentaire du bloc dit pourquoi il est là. Le guide
explique le détail.

| Cas d'usage | Mots à chercher | Fichier | Page du guide |
|---|---|---|---|
| **Fichiers et réglages généraux** | | | |
| Ce que Shinken lit, comportement général | `cfg_dir`, `no_event_handlers_during_downtimes` | [shinken.cfg](shinken.cfg) | [directives](../../admin/reference/directives-shinken-cfg.md) |
| Refuser une définition en double | `conflict_policy` | [shinken.cfg](shinken.cfg) | [modèles](../../admin/10-templates-heritage.md) |
| Choisir entre deux définitions du même hôte | `definition_order` | [60](objets/60-hotes-lyon.cfg) | [modèles](../../admin/10-templates-heritage.md) |
| HTTPS entre les daemons | `use_ssl`, `ca_cert` | [shinken.cfg](shinken.cfg) | [sécurité](../../exploitation/09-securite.md) |
| Envoyer les métriques à une base de courbes | `service_perfdata_command`, `host_perfdata_command` | [shinken.cfg](shinken.cfg) | [directives](../../admin/reference/directives-shinken-cfg.md) |
| Relayer des résultats à une autre supervision | `ocsp_command`, `obsess_over_services` | [shinken.cfg](shinken.cfg) | [directives](../../admin/reference/directives-shinken-cfg.md) |
| **Plusieurs machines, plusieurs sites** | | | |
| Deux sites autonomes, un broker qui voit tout | `realm_members`, `manage_sub_realms` | [10](objets/10-realms-daemons.cfg) | [architecture](../../admin/20-architecture-distribuee.md) |
| Partager les hôtes entre deux schedulers | `weight`, `retention-partagee` | [10](objets/10-realms-daemons.cfg) | [rétention](../../admin/25-retention.md) |
| Arbiter, scheduler, reactionner et broker de secours | `spare`, `host_name` | [10](objets/10-realms-daemons.cfg) | [haute disponibilité](../../exploitation/15-haute-disponibilite.md) |
| Poller et reactionner derrière un pare-feu | `passive` | [10](objets/10-realms-daemons.cfg) | [architecture](../../admin/20-architecture-distribuee.md) |
| Daemon vu par deux adresses (NAT) | `satellitemap` | [10](objets/10-realms-daemons.cfg) | [scheduler](../../admin/reference/objet-scheduler.md) |
| Poller réservé à une zone | `poller_tags`, `dmz` | [10](objets/10-realms-daemons.cfg) | [architecture](../../admin/20-architecture-distribuee.md) |
| Poller réservé à une commande, délai propre | `poller_tag`, `timeout` | [40](objets/40-commandes.cfg) | [command](../../admin/reference/objet-command.md) |
| Reactionner réservé aux SMS | `reactionner_tags`, `sms` | [10](objets/10-realms-daemons.cfg) | [architecture](../../admin/20-architecture-distribuee.md) |
| Deux brokers actifs | `broker_complete_links` | [10](objets/10-realms-daemons.cfg) | [haute disponibilité](../../exploitation/15-haute-disponibilite.md) |
| Limite de mémoire d'un daemon | `harakiri_threshold` | [10](objets/10-realms-daemons.cfg) | [broker](../../admin/reference/objet-broker.md) |
| Receiver qui parle aux schedulers | `direct_routing`, `tube-receiver` | [10](objets/10-realms-daemons.cfg) | [receiver](../../admin/reference/objet-receiver.md) |
| Fichier nagios.cmd des anciens scripts | `named-pipe` | [10](objets/10-realms-daemons.cfg) | [résultats passifs](../../admin/15-checks-passifs-commandes-externes.md) |
| Second Livestatus en lecture seule | `allow_commands`, `require_authuser`, `read_only` | [15](objets/15-modules.cfg) | [modules](../../admin/reference/parametres-modules.md) |
| **Périodes** | | | |
| Dates, énième jour du mois, tous les N jours | `sunday 2`, `day -1`, `2027-01-04 / 14` | [20](objets/20-periodes.cfg) | [périodes](../../admin/18-periodes-de-temps.md) |
| Exclure et hériter | `exclude`, `semaine-usine` | [20](objets/20-periodes.cfg) | [périodes](../../admin/18-periodes-de-temps.md) |
| **Contacts et notifications** | | | |
| Deux canaux pour un contact, SMS la nuit | `notificationways`, `min_business_impact` | [30](objets/30-contacts-notifications.cfg) | [notifications](../../admin/17-notifications.md) |
| Un programme prévenu comme une personne | `ouvrir-ticket`, `_FILE_ATTENTE` | [30](objets/30-contacts-notifications.cfg) | [notifications](../../admin/17-notifications.md) |
| Compte en consultation, compte administrateur | `can_submit_commands`, `is_admin` | [30](objets/30-contacts-notifications.cfg) | [contact](../../admin/reference/objet-contact.md) |
| Variables d'environnement pour un seul script | `enable_environment_macros` | [40](objets/40-commandes.cfg) | [command](../../admin/reference/objet-command.md) |
| **Modèles, macros et groupes** | | | |
| Plusieurs modèles, ajouter à une liste héritée | `use`, `+production`, `labels` | [50](objets/50-modeles.cfg) | [modèles](../../admin/10-templates-heritage.md) |
| Services donnés par un modèle d'hôte | `register`, `vauquelin-linux` | [50](objets/50-modeles.cfg) | [modèles](../../admin/10-templates-heritage.md) |
| Seuils sur l'hôte, lus par un service commun | `_DISK_WARN`, `$_HOSTDISK_WARN$` | [50](objets/50-modeles.cfg) | [macros](../../admin/11-macros.md) |
| Trois façons de remplir un groupe | `members`, `hostgroup_members`, `servicegroup_members` | [55](objets/55-groupes.cfg) | [groupes](../../admin/12-groupes.md) |
| Realm donné par un groupe | `realm` | [55](objets/55-groupes.cfg) | [hostgroup](../../admin/reference/objet-hostgroup.md) |
| **Hôtes** | | | |
| Topologie : une panne du réseau, une alerte | `parents` | [60](objets/60-hotes-lyon.cfg) | [dépendances](../../admin/13-dependances-escalades.md) |
| Notes, liens, icônes, seconde adresse | `notes_url`, `action_url`, `icon_image`, `address1` | [60](objets/60-hotes-lyon.cfg) | [interface web](../../admin/03-interface-web.md) |
| Les mêmes, à l'ancienne | `define hostextinfo` | [60](objets/60-hotes-lyon.cfg) | [hostextinfo](../../admin/reference/objet-hostextinfo.md) |
| Retirer ou changer un service commun | `service_excludes`, `service_overrides` | [60](objets/60-hotes-lyon.cfg) | [modèles](../../admin/10-templates-heritage.md) |
| Ne garder qu'un service | `service_includes` | [60](objets/60-hotes-lyon.cfg) | [modèles](../../admin/10-templates-heritage.md) |
| Effacer une valeur héritée | `null` | [60](objets/60-hotes-lyon.cfg) | [modèles](../../admin/10-templates-heritage.md) |
| Hôte de la DMZ | `poller_tag` | [60](objets/60-hotes-lyon.cfg) | [architecture](../../admin/20-architecture-distribuee.md) |
| Hôte jamais testé, état de départ | `_internal_host_up`, `initial_state` | [60](objets/60-hotes-lyon.cfg) | [exécution des checks](../../admin/05-execution-des-checks.md) |
| Hôtes d'un autre site | `vauquelin-annecy` | [61](objets/61-hotes-annecy.cfg) | [architecture](../../admin/20-architecture-distribuee.md) |
| **Services** | | | |
| Expression de groupes, tous les hôtes | `(linux\|windows)&production&!recette`, `*&!(reseau\|sans-ping)` | [70](objets/70-services.cfg) | [groupes](../../admin/12-groupes.md) |
| Agent NRPE | `check_nrpe` | [70](objets/70-services.cfg) | [recette NRPE](../../admin/recettes/linux-nrpe.md) |
| SSH, sans agent | `check_by_ssh` | [70](objets/70-services.cfg) | [recette SSH](../../admin/recettes/linux-ssh.md) |
| SNMP | `check_snmp_uptime`, `check_snmp_interface` | [70](objets/70-services.cfg) | [recette SNMP](../../admin/recettes/snmp.md) |
| API JSON | `check_api_json_threshold` | [70](objets/70-services.cfg) | [recette API](../../admin/recettes/api-rest.md) |
| Certificat | `check_https_certificate_verified` | [70](objets/70-services.cfg) | [recette HTTP](../../admin/recettes/http-tls.md) |
| Base de données | `check_mysql` | [70](objets/70-services.cfg) | [recette bases](../../admin/recettes/bases-de-donnees.md) |
| DNS | `check_dns` | [70](objets/70-services.cfg) | [recette DNS](../../admin/recettes/dns.md) |
| Adresse, état ou macro d'un autre objet | `$HOSTADDRESS:srv-bdd-01$`, `$SERVICESTATEID:srv-bdd-01:MySQL$` | [70](objets/70-services.cfg) | [macros](../../admin/11-macros.md) |
| Service qui prend tout de son hôte | `Cache Varnish` | [70](objets/70-services.cfg) | [modèles](../../admin/10-templates-heritage.md) |
| Service servi avant les autres | `priority`, `time_to_orphanage` | [70](objets/70-services.cfg) | [service](../../admin/reference/objet-service.md) |
| Notes et icône d'un service, à l'ancienne | `define serviceextinfo` | [70](objets/70-services.cfg) | [serviceextinfo](../../admin/reference/objet-serviceextinfo.md) |
| Un service par disque, avec ses seuils | `duplicate_foreach`, `_DISQUES`, `$VALUE2$` | [75](objets/75-services-generes.cfg) | [services générés](../../admin/22-duplicate-foreach.md) |
| Un service par port, dépendance port par port | `_PORTS`, `default_value`, `service_dependencies` | [75](objets/75-services-generes.cfg) | [services générés](../../admin/22-duplicate-foreach.md) |
| Plages de clés, clé retirée | `101[01-04]`, `_!PORTS` | [61](objets/61-hotes-annecy.cfg) | [services générés](../../admin/22-duplicate-foreach.md) |
| **Résultats passifs et réactions** | | | |
| Résultat reçu, alerte si rien n'arrive | `passive_checks_enabled`, `freshness_threshold` | [78](objets/78-passifs-et-reactions.cfg) | [résultats passifs](../../admin/15-checks-passifs-commandes-externes.md) |
| Une alerte pour chaque événement | `is_volatile` | [78](objets/78-passifs-et-reactions.cfg) | [flapping](../../admin/14-flapping-et-event-handlers.md) |
| Garder chaque changement du texte | `stalking_options` | [78](objets/78-passifs-et-reactions.cfg) | [flapping](../../admin/14-flapping-et-event-handlers.md) |
| Service instable, seuils de flapping | `low_flap_threshold`, `flap_detection_options` | [78](objets/78-passifs-et-reactions.cfg) | [flapping](../../admin/14-flapping-et-event-handlers.md) |
| Réparer seul, prévenir plus tard | `event_handler`, `first_notification_delay` | [78](objets/78-passifs-et-reactions.cfg) | [event handlers](../../admin/14-flapping-et-event-handlers.md), [service](../../admin/reference/objet-service.md) |
| Une réaction commune | `global_service_event_handler` | [shinken.cfg](shinken.cfg) | [event handlers](../../admin/14-flapping-et-event-handlers.md) |
| Une photo au moment de la panne | `snapshot_enabled`, `snapshot_command` | [78](objets/78-passifs-et-reactions.cfg) | [snapshots](../../admin/14-flapping-et-event-handlers.md) |
| Trigger : quelques lignes de Python | `trigger` | [78](objets/78-passifs-et-reactions.cfg) | [triggers](../../admin/21-business-rules.md) |
| Trigger dans un fichier, sur plusieurs services | `perfs`, `set_value` | [moyenne-https.trig](triggers/moyenne-https.trig) | [triggers](../../admin/21-business-rules.md) |
| Maintenance à heures fixes | `maintenance_period` | [78](objets/78-passifs-et-reactions.cfg) | [downtimes](../../admin/04-acquitter-et-planifier-un-downtime.md) |
| Maintenance décidée par un autre outil | `maintenance_check_command` | [60](objets/60-hotes-lyon.cfg) | [downtimes](../../admin/04-acquitter-et-planifier-un-downtime.md) |
| **Selon l'heure** | | | |
| Autre commande | `define checkmodulation`, `checkmodulations` | [80](objets/80-modulations.cfg) | [modulations](../../admin/18-periodes-de-temps.md) |
| Autres seuils | `define macromodulation` | [80](objets/80-modulations.cfg) | [modulations](../../admin/18-periodes-de-temps.md) |
| CRITICAL devient WARNING | `define resultmodulation`, `resultmodulations` | [80](objets/80-modulations.cfg) | [modulations](../../admin/18-periodes-de-temps.md) |
| Autre importance | `define businessimpactmodulation`, `business_impact_modulations` | [80](objets/80-modulations.cfg) | [modulations](../../admin/18-periodes-de-temps.md) |
| **Services métier** | | | |
| ET, OU, NON, texte affiché | `Boutique en ligne`, `bp_rule!!srv-recette-01`, `business_rule_output_template` | [90](objets/90-metier.cfg) | [business rules](../../admin/21-business-rules.md) |
| N parmi, pourcentage, trois seuils | `2 of:`, `-1 of:`, `50% of:`, `2,1,3 of:` | [90](objets/90-metier.cfg) | [business rules](../../admin/21-business-rules.md) |
| Choisir par groupe, nom, label ou modèle | `g:frontaux`, `r:^srv-web-[0-9]+`, `l:prod`, `t:vauquelin-annecy` | [90](objets/90-metier.cfg) | [business rules](../../admin/21-business-rules.md) |
| Se taire si la cause est déjà prise en charge | `business_rule_smart_notifications`, `business_rule_downtime_as_ack` | [90](objets/90-metier.cfg) | [business rules](../../admin/21-business-rules.md) |
| Une règle par hôte | `$HOSTNAME$,HTTPS` | [90](objets/90-metier.cfg) | [business rules](../../admin/21-business-rules.md) |
| Une grappe vue comme un hôte | `business_rule_host_notification_options` | [90](objets/90-metier.cfg) | [business rules](../../admin/21-business-rules.md) |
| **Dépendances et escalades** | | | |
| Dépendance entre hôtes, entre services | `define hostdependency`, `define servicedependency` | [95](objets/95-dependances-escalades.cfg) | [dépendances](../../admin/13-dependances-escalades.md) |
| Dépendance dans chaque hôte d'un groupe | `explode_hostgroup` | [95](objets/95-dependances-escalades.cfg) | [dépendances](../../admin/13-dependances-escalades.md) |
| Escalade par le temps | `define escalation`, `define hostescalation` | [95](objets/95-dependances-escalades.cfg) | [escalades](../../admin/13-dependances-escalades.md) |
| Escalade par le nombre d'alertes | `define serviceescalation` | [95](objets/95-dependances-escalades.cfg) | [escalades](../../admin/13-dependances-escalades.md) |
| **Autour de Shinken** | | | |
| Commandes d'un opérateur ou d'un script | `COMMAND` | [commande_externe.py](scripts/commande_externe.py) | [commandes externes](../../admin/reference/commandes-externes.md) |
| Créer les hôtes depuis un inventaire | `define discoveryrun`, `define discoveryrule` | [regles.cfg](decouverte/regles.cfg) | [découverte](../../admin/23-decouverte.md) |
| Configuration de la découverte | `$INVENTAIRE$` | [discovery.cfg](decouverte/discovery.cfg) | [découverte](../../admin/23-decouverte.md) |

## Les scripts

Cinq petits programmes, à copier dans `plugins-local/` et à adapter :

| Script | Rôle | Il faut |
|---|---|---|
| `envoyer_sms.sh` | dépose un SMS pour le modem | `smstools`, et le droit d'écrire dans `/var/spool/sms/outgoing` |
| `relancer_apache.sh` | relance Apache au deuxième échec | une clé SSH limitée à cette action |
| `ouvrir_ticket.py` | envoie l'alerte en JSON à une API | l'URL et le jeton de votre outil ; les noms des champs sont à adapter |
| `envoyer_metriques.py` | envoie les mesures à Graphite | un port 2003 ouvert au reactionner |
| `commande_externe.py` | envoie une commande externe à un Livestatus | `allow_commands 1` ; le lancer sur la machine du broker, ou ouvrir `host` et `allowed_hosts` de son module |

Deux commandes d'opérateur, depuis la machine du broker :

```bash
# Les trois frontaux en downtime pendant deux heures
commande_externe.py SCHEDULE_HOSTGROUP_SVC_DOWNTIME frontaux @+0 @+7200 1 0 0 exploitation 'Mise à jour'

# Un acquittement qui s'efface seul après quatre heures, si la panne est encore là
commande_externe.py ACKNOWLEDGE_SVC_PROBLEM_EXPIRE srv-erp-01 Mémoire 2 1 1 @+14400 exploitation 'Barrette commandée'
```

## Les pièges que cet exemple évite

- **Une apostrophe est refusée** dans `service_description`. Les accents sont acceptés.
- **Un modèle a `name` et `register 0`.** Avec un `host_name` en plus, ce n'est plus un modèle.
- **Une business rule reste dans un realm**, comme les parents et les dépendances.
- **Des hôtes liés vont sur un seul scheduler.** Trop de liens, et le second scheduler n'a rien.
- **Les périodes qui ont une année** (`2027-05-07`) sont à revoir chaque année.
- **Une commande par résultat** (métriques, relais) coûte un processus à chaque fois.

## Ce qu'il ne montre pas

- Les scans du réseau avec `nmap` : [découverte](../../admin/23-decouverte.md).
- Les notifications par XMPP : `etc/commands/notify-*-by-xmpp.cfg`.
- L'envoi des métriques internes à StatsD : [métriques](../../admin/27-metriques.md).
- L'interface web : [Thruk](../../admin/03-interface-web.md).
- Des directives rares, expliquées dans la [référence](../../admin/reference/README.md) :
  `ochp_command` (relayer les hôtes), `shared_secret_file`, `hard_ssl_name_check`, `use_timezone`,
  `business_rule_service_notification_options`, `contactgroup_members`,
  `accept_passive_unknown_check_results`.
- Les directives de Nagios que cette version accepte sans les utiliser : la même référence les
  donne à part.
