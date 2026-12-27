<!-- Page générée par doc/tools/gen_reference.py : ne pas la modifier à la main. Les textes sont dans doc/tools/reference_texts.py. -->

# Macros

Shinken remplace une macro `$NOM$` par sa valeur avant de lancer une commande. Voir [macros](../11-macros.md) pour l'usage. Une macro inconnue est remplacée par du vide.

Les caractères de `illegal_macro_output_chars` ([shinken.cfg](directives-shinken-cfg.md)) sont retirés des macros qui viennent d'un plugin ou d'un utilisateur : `$HOSTACKAUTHOR$`, `$HOSTACKAUTHORALIAS$`, `$HOSTACKAUTHORNAME$`, `$HOSTACKCOMMENT$`, `$HOSTOUTPUT$`, `$HOSTPERFDATA$`, `$LASTHOSTPERFDATA$`, `$LASTSERVICEPERFDATA$`, `$LONGHOSTOUTPUT$`, `$LONGSERVICEOUTPUT$`, `$NOTIFICATIONAUTHOR$`, `$NOTIFICATIONAUTHORALIAS$`, `$NOTIFICATIONAUTHORNAME$`, `$NOTIFICATIONCOMMENT$`, `$SERVICEACKAUTHOR$`, `$SERVICEACKAUTHORALIAS$`, `$SERVICEACKAUTHORNAME$`, `$SERVICEACKCOMMENT$`, `$SERVICEOUTPUT$`, `$SERVICEPERFDATA$`.

## Macros particulières

| Macro | Valeur |
|---|---|
| `$ARG1$` … `$ARGn$` | Arguments de la commande, écrits après `!` dans `check_command`. |
| `$USER1$` … `$USER256$`, `$NOM$` | Macros de ressource, créées par une ligne `$NOM$=valeur` (dossier `resource.d`). |
| `$_HOSTNOM$`, `$_SERVICENOM$`, `$_CONTACTNOM$` | Macro personnalisée `_NOM` de l'hôte, du service ou du contact. |
| `$HOSTSTATE:hôte$`, `$SERVICESTATE:hôte:service$` | Macro d'un autre objet, dont le nom suit le `:`. |

## Macros globales

| Macro | Valeur |
|---|---|
| `$LONGDATETIME$` | Date et heure : `Mon 04 Jan 14:05:09 CET 2027`. |
| `$SHORTDATETIME$` | Date et heure : `04-01-2027 14:05:09`. |
| `$DATE$` | Date : `04-01-2027`. |
| `$TIME$` | Heure : `14:05:09`. |
| `$TIMET$` | Horodatage Unix, en secondes. |
| `$PROCESSSTARTTIME$` | Heure où le scheduler a chargé sa configuration (démarrage ou rechargement), en horodatage Unix. |
| `$EVENTSTARTTIME$` | Identique à `$PROCESSSTARTTIME$`. |
| `$TOTALHOSTSUP$` | Nombre d'hôtes UP. |
| `$TOTALHOSTSDOWN$` | Nombre d'hôtes DOWN. |
| `$TOTALHOSTSUNREACHABLE$` | Nombre d'hôtes UNREACHABLE. |
| `$TOTALHOSTSDOWNUNHANDLED$` | Nombre d'hôtes DOWN, ni acquittés, ni en downtime. |
| `$TOTALHOSTSUNREACHABLEUNHANDLED$` | Nombre d'hôtes UNREACHABLE, ni acquittés, ni en downtime. |
| `$TOTALHOSTPROBLEMS$` | Nombre de problèmes d'hôtes. |
| `$TOTALHOSTPROBLEMSUNHANDLED$` | Nombre de problèmes d'hôtes, ni acquittés, ni en downtime. |
| `$TOTALSERVICESOK$` | Nombre de services OK. |
| `$TOTALSERVICESWARNING$` | Nombre de services WARNING. |
| `$TOTALSERVICESCRITICAL$` | Nombre de services CRITICAL. |
| `$TOTALSERVICESUNKNOWN$` | Nombre de services UNKNOWN. |
| `$TOTALSERVICESWARNINGUNHANDLED$` | Nombre de services WARNING, ni acquittés, ni en downtime. |
| `$TOTALSERVICESCRITICALUNHANDLED$` | Nombre de services CRITICAL, ni acquittés, ni en downtime. |
| `$TOTALSERVICESUNKNOWNUNHANDLED$` | Nombre de services UNKNOWN, ni acquittés, ni en downtime. |
| `$TOTALSERVICEPROBLEMS$` | Nombre de problèmes de services. |
| `$TOTALSERVICEPROBLEMSUNHANDLED$` | Nombre de problèmes de services, ni acquittés, ni en downtime. |
| `$PREFIX$` | Directive `prefix` de shinken.cfg. |
| `$COMMANDFILE$` | Directive `command_file` de shinken.cfg. |

Toujours vides, gardées pour les commandes écrites pour Nagios : `$ADMINEMAIL$`, `$ADMINPAGER$`, `$COMMENTDATAFILE$`, `$DOWNTIMEDATAFILE$`, `$HOSTPERFDATAFILE$`, `$LOGFILE$`, `$MAINCONFIGFILE$`, `$OBJECTCACHEFILE$`, `$RESOURCEFILE$`, `$RETENTIONDATAFILE$`, `$SERVICEPERFDATAFILE$`, `$STATUSDATAFILE$`, `$TEMPFILE$`, `$TEMPPATH$`.

## Macros de notification

Elles n'existent que dans une commande de notification.

| Macro | Valeur |
|---|---|
| `$NOTIFICATIONTYPE$` | `PROBLEM`, `RECOVERY`, `ACKNOWLEDGEMENT`, `CUSTOM`, `FLAPPINGSTART`, `FLAPPINGSTOP`, `FLAPPINGDISABLED`, `DOWNTIMESTART`, `DOWNTIMEEND` ou `DOWNTIMECANCELLED`. |
| `$NOTIFICATIONRECIPIENTS$` | Nom du contact prévenu. |
| `$NOTIFICATIONISESCALATED$` | `True` si une escalade s'applique, sinon `False`. |
| `$NOTIFICATIONAUTHOR$` | Auteur de l'acquittement ou de la notification manuelle. |
| `$NOTIFICATIONAUTHORNAME$` | `contact_name` de l'auteur. Vide si `$NOTIFICATIONAUTHOR$` n'est ni le nom ni l'alias d'un contact. |
| `$NOTIFICATIONAUTHORALIAS$` | `alias` de l'auteur, dans le même cas. |
| `$NOTIFICATIONCOMMENT$` | Commentaire de l'acquittement ou de la notification manuelle. |
| `$HOSTNOTIFICATIONNUMBER$` | Numéro de la notification pour ce problème d'hôte. |
| `$HOSTNOTIFICATIONID$` | Identifiant unique de la notification. |
| `$SERVICENOTIFICATIONNUMBER$` | Numéro de la notification pour ce problème de service. |
| `$SERVICENOTIFICATIONID$` | Identifiant unique de la notification. |

## Macros de l'hôte

| Macro | Valeur |
|---|---|
| `$FULLNAME$` | Nom de l'hôte, ou `hôte/service`. |
| `$HOSTACKAUTHOR$` | Auteur de l'acquittement en cours. |
| `$HOSTACKAUTHORALIAS$` | Auteur de l'acquittement en cours. |
| `$HOSTACKAUTHORNAME$` | Auteur de l'acquittement en cours. |
| `$HOSTACKCOMMENT$` | Commentaire de l'acquittement en cours. |
| `$HOSTACTIONURL$` | Directive `action_url`. |
| `$HOSTADDRESS$` | Directive `address`. |
| `$HOSTADDRESS0$` | Directive `address0`. |
| `$HOSTADDRESS1$` | Directive `address1`. |
| `$HOSTADDRESS10$` | Directive `address10`. |
| `$HOSTADDRESS11$` | Directive `address11`. |
| `$HOSTADDRESS12$` | Directive `address12`. |
| `$HOSTADDRESS13$` | Directive `address13`. |
| `$HOSTADDRESS14$` | Directive `address14`. |
| `$HOSTADDRESS15$` | Directive `address15`. |
| `$HOSTADDRESS16$` | Directive `address16`. |
| `$HOSTADDRESS17$` | Directive `address17`. |
| `$HOSTADDRESS18$` | Directive `address18`. |
| `$HOSTADDRESS19$` | Directive `address19`. |
| `$HOSTADDRESS2$` | Directive `address2`. |
| `$HOSTADDRESS20$` | Directive `address20`. |
| `$HOSTADDRESS21$` | Directive `address21`. |
| `$HOSTADDRESS22$` | Directive `address22`. |
| `$HOSTADDRESS23$` | Directive `address23`. |
| `$HOSTADDRESS24$` | Directive `address24`. |
| `$HOSTADDRESS25$` | Directive `address25`. |
| `$HOSTADDRESS26$` | Directive `address26`. |
| `$HOSTADDRESS27$` | Directive `address27`. |
| `$HOSTADDRESS28$` | Directive `address28`. |
| `$HOSTADDRESS29$` | Directive `address29`. |
| `$HOSTADDRESS3$` | Directive `address3`. |
| `$HOSTADDRESS30$` | Directive `address30`. |
| `$HOSTADDRESS31$` | Directive `address31`. |
| `$HOSTADDRESS4$` | Directive `address4`. |
| `$HOSTADDRESS5$` | Directive `address5`. |
| `$HOSTADDRESS6$` | Directive `address6`. |
| `$HOSTADDRESS7$` | Directive `address7`. |
| `$HOSTADDRESS8$` | Directive `address8`. |
| `$HOSTADDRESS9$` | Directive `address9`. |
| `$HOSTALIAS$` | Directive `alias`. |
| `$HOSTATTEMPT$` | Numéro de l'essai en cours. |
| `$HOSTBUSINESSIMPACT$` | Directive `business_impact`. |
| `$HOSTCHECKCOMMAND$` | Commande de check. |
| `$HOSTDISPLAYNAME$` | Directive `display_name`. |
| `$HOSTDOWNTIME$` | Nombre de downtimes en cours. |
| `$HOSTDURATION$` | Temps passé dans l'état : `01h 05m 09s`. |
| `$HOSTDURATIONSEC$` | Temps passé dans l'état, en secondes. |
| `$HOSTEVENTID$` | Identifiant du dernier changement d'état. |
| `$HOSTEXECUTIONTIME$` | Durée du dernier check, en secondes. |
| `$HOSTGROUPNAME$` | Premier groupe de l'objet. |
| `$HOSTGROUPNAMES$` | Tous les groupes de l'objet, séparés par des virgules. |
| `$HOSTLATENCY$` | Retard du dernier check, en secondes. |
| `$HOSTNAME$` | Directive `host_name`. |
| `$HOSTNOTES$` | Directive `notes`. |
| `$HOSTNOTESURL$` | Directive `notes_url`. |
| `$HOSTOUTPUT$` | Première ligne de la sortie du check. |
| `$HOSTPERCENTCHANGE$` | Pourcentage de changements d'état, pour le flapping. |
| `$HOSTPERFDATA$` | Données de performance du dernier check. |
| `$HOSTPROBLEMID$` | Identifiant du problème en cours. 0 = aucun. |
| `$HOSTREALM$` | Realm de l'hôte. |
| `$HOSTSTATE$` | État : `UP`, `DOWN`, `UNREACHABLE`, ou `OK`, `WARNING`, `CRITICAL`, `UNKNOWN`. |
| `$HOSTSTATEID$` | État, en nombre. Hôte : 0 UP, 1 DOWN, 2 UNREACHABLE. Service : 0 à 3. |
| `$HOSTSTATETYPE$` | `SOFT` (pas encore confirmé) ou `HARD` (confirmé). |
| `$LASTHOSTCHECK$` | Horodatage du dernier check. |
| `$LASTHOSTDOWN$` | Horodatage du dernier état DOWN. |
| `$LASTHOSTEVENTID$` | Identifiant du changement d'état précédent. |
| `$LASTHOSTPERFDATA$` | Données de performance du check précédent. |
| `$LASTHOSTPROBLEMID$` | Identifiant du problème précédent. |
| `$LASTHOSTSTATE$` | État précédent. |
| `$LASTHOSTSTATECHANGE$` | Horodatage du dernier changement d'état. |
| `$LASTHOSTSTATEID$` | État précédent, en nombre. |
| `$LASTHOSTUNREACHABLE$` | Horodatage du dernier état UNREACHABLE. |
| `$LASTHOSTUP$` | Horodatage du dernier état UP. |
| `$LONGHOSTOUTPUT$` | Lignes suivantes de la sortie du check, séparées par `\n`. |
| `$MAXHOSTATTEMPTS$` | Directive `max_check_attempts`. |
| `$SHORTSTATUS$` | État sur une lettre, pour `business_rule_output_template`. Hôte : `U`, `D`, `N`. Service : `O`, `W`, `C`, `U`. |
| `$STATUS$` | État, pour `business_rule_output_template`. |
| `$TOTALHOSTSERVICES$` | Nombre de services de l'hôte. |
| `$TOTALHOSTSERVICESCRITICAL$` | Nombre de services CRITICAL de l'hôte. |
| `$TOTALHOSTSERVICESOK$` | Nombre de services OK de l'hôte. |
| `$TOTALHOSTSERVICESUNKNOWN$` | Nombre de services UNKNOWN de l'hôte. |
| `$TOTALHOSTSERVICESWARNING$` | Nombre de services WARNING de l'hôte. |

## Macros du service

| Macro | Valeur |
|---|---|
| `$FULLNAME$` | Nom de l'hôte, ou `hôte/service`. |
| `$LASTSERVICECHECK$` | Horodatage du dernier check. |
| `$LASTSERVICECRITICAL$` | Horodatage du dernier état CRITICAL. |
| `$LASTSERVICEEVENTID$` | Identifiant du changement d'état précédent. |
| `$LASTSERVICEOK$` | Horodatage du dernier état OK. |
| `$LASTSERVICEPERFDATA$` | Données de performance du check précédent. |
| `$LASTSERVICEPROBLEMID$` | Identifiant du problème précédent. |
| `$LASTSERVICESTATE$` | État précédent. |
| `$LASTSERVICESTATECHANGE$` | Horodatage du dernier changement d'état. |
| `$LASTSERVICESTATEID$` | État précédent, en nombre. |
| `$LASTSERVICEUNKNOWN$` | Horodatage du dernier état UNKNOWN. |
| `$LASTSERVICEWARNING$` | Horodatage du dernier état WARNING. |
| `$LONGSERVICEOUTPUT$` | Lignes suivantes de la sortie du check, séparées par `\n`. |
| `$MAXSERVICEATTEMPTS$` | Directive `max_check_attempts`. |
| `$SERVICEACKAUTHOR$` | Auteur de l'acquittement en cours. |
| `$SERVICEACKAUTHORALIAS$` | Auteur de l'acquittement en cours. |
| `$SERVICEACKAUTHORNAME$` | Auteur de l'acquittement en cours. |
| `$SERVICEACKCOMMENT$` | Commentaire de l'acquittement en cours. |
| `$SERVICEACTIONURL$` | Directive `action_url`. |
| `$SERVICEATTEMPT$` | Numéro de l'essai en cours. |
| `$SERVICEBUSINESSIMPACT$` | Directive `business_impact`. |
| `$SERVICECHECKCOMMAND$` | Commande de check. |
| `$SERVICEDESC$` | Directive `service_description`. |
| `$SERVICEDISPLAYNAME$` | Directive `display_name`. |
| `$SERVICEDOWNTIME$` | Nombre de downtimes en cours. |
| `$SERVICEDURATION$` | Temps passé dans l'état : `01h 05m 09s`. |
| `$SERVICEDURATIONSEC$` | Temps passé dans l'état, en secondes. |
| `$SERVICEEVENTID$` | Identifiant du dernier changement d'état. |
| `$SERVICEEXECUTIONTIME$` | Durée du dernier check, en secondes. |
| `$SERVICEGROUPNAME$` | Premier groupe de l'objet. |
| `$SERVICEGROUPNAMES$` | Tous les groupes de l'objet, séparés par des virgules. |
| `$SERVICEISVOLATILE$` | Directive `is_volatile`. |
| `$SERVICELATENCY$` | Retard du dernier check, en secondes. |
| `$SERVICENOTES$` | Directive `notes`. |
| `$SERVICENOTESURL$` | Directive `notes_url`. |
| `$SERVICEOUTPUT$` | Première ligne de la sortie du check. |
| `$SERVICEPERCENTCHANGE$` | Pourcentage de changements d'état, pour le flapping. |
| `$SERVICEPERFDATA$` | Données de performance du dernier check. |
| `$SERVICEPROBLEMID$` | Identifiant du problème en cours. 0 = aucun. |
| `$SERVICESTATE$` | État : `UP`, `DOWN`, `UNREACHABLE`, ou `OK`, `WARNING`, `CRITICAL`, `UNKNOWN`. |
| `$SERVICESTATEID$` | État, en nombre. Hôte : 0 UP, 1 DOWN, 2 UNREACHABLE. Service : 0 à 3. |
| `$SERVICESTATETYPE$` | `SOFT` (pas encore confirmé) ou `HARD` (confirmé). |
| `$SHORTSTATUS$` | État sur une lettre, pour `business_rule_output_template`. Hôte : `U`, `D`, `N`. Service : `O`, `W`, `C`, `U`. |
| `$STATUS$` | État, pour `business_rule_output_template`. |

## Macros du contact

| Macro | Valeur |
|---|---|
| `$CONTACTADDRESS1$` | Directive `address1`. |
| `$CONTACTADDRESS2$` | Directive `address2`. |
| `$CONTACTADDRESS3$` | Directive `address3`. |
| `$CONTACTADDRESS4$` | Directive `address4`. |
| `$CONTACTADDRESS5$` | Directive `address5`. |
| `$CONTACTADDRESS6$` | Directive `address6`. |
| `$CONTACTALIAS$` | Directive `alias`. |
| `$CONTACTEMAIL$` | Directive `email`. |
| `$CONTACTGROUPNAME$` | Premier groupe de l'objet. |
| `$CONTACTGROUPNAMES$` | Tous les groupes de l'objet, séparés par des virgules. |
| `$CONTACTNAME$` | Directive `contact_name`. |
| `$CONTACTPAGER$` | Directive `pager`. |

## Macros d'un groupe d'hôtes

| Macro | Valeur |
|---|---|
| `$HOSTGROUPACTIONURL$` | Directive `action_url`. |
| `$HOSTGROUPALIAS$` | Directive `alias`. |
| `$HOSTGROUPMEMBERS$` | Directive `members`. |
| `$HOSTGROUPNOTES$` | Directive `notes`. |
| `$HOSTGROUPNOTESURL$` | Directive `notes_url`. |

## Macros d'un groupe de services

| Macro | Valeur |
|---|---|
| `$SERVICEGROUPACTIONURL$` | Directive `action_url`. |
| `$SERVICEGROUPALIAS$` | Directive `alias`. |
| `$SERVICEGROUPMEMBERS$` | Directive `members`. |
| `$SERVICEGROUPNOTES$` | Directive `notes`. |
| `$SERVICEGROUPNOTESURL$` | Directive `notes_url`. |

## Macros d'un groupe de contacts

| Macro | Valeur |
|---|---|
| `$CONTACTGROUPALIAS$` | Directive `alias`. |
| `$CONTACTGROUPMEMBERS$` | Directive `members`. |

## Macros d'un realm

| Macro | Valeur |
|---|---|
| `$REALMMEMBERS$` | Directive `members`. |
| `$REALMNAME$` | Directive `realm_name`. |

Retour à l'[index de la référence](README.md).
