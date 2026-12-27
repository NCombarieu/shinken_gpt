<!-- Page générée par doc/tools/gen_reference.py : ne pas la modifier à la main. Les textes sont dans doc/tools/reference_texts.py. -->

# Référence de la configuration

Pages générées depuis le code de cette version. Elles disent aussi ce que Shinken accepte sans s'en servir. Pour comprendre les notions, commencer par le [parcours administrateur](../README.md).

| Où l'écrire | Page |
|---|---|
| `shinken.cfg` | [Directives de shinken.cfg](directives-shinken-cfg.md) |
| `daemons/*.ini` | [Options des daemons](options-daemons-ini.md) |
| `modules/*.cfg` | [Paramètres des modules](parametres-modules.md) |
| environnement, `.env` | [Variables d'environnement](variables-environnement.md) |
| lignes de commande des objets `command` | [Macros](macros.md) |
| Livestatus, `nagios.cmd` | [Commandes externes](commandes-externes.md) |

## Objets de configuration

- [Hôte (host)](objet-host.md)
- [Service (service)](objet-service.md)
- [Contact (contact)](objet-contact.md)
- [Commande (command)](objet-command.md)
- [Période de temps (timeperiod)](objet-timeperiod.md)
- [Groupe d'hôtes (hostgroup)](objet-hostgroup.md)
- [Groupe de services (servicegroup)](objet-servicegroup.md)
- [Groupe de contacts (contactgroup)](objet-contactgroup.md)
- [Mode de notification (notificationway)](objet-notificationway.md)
- [Dépendance d'hôte (hostdependency)](objet-hostdependency.md)
- [Dépendance de service (servicedependency)](objet-servicedependency.md)
- [Escalade (escalation)](objet-escalation.md)
- [Escalade d'hôte (hostescalation)](objet-hostescalation.md)
- [Escalade de service (serviceescalation)](objet-serviceescalation.md)
- [Realm (realm)](objet-realm.md)
- [Module (module)](objet-module.md)
- [Daemon arbiter (arbiter)](objet-arbiter.md)
- [Daemon scheduler (scheduler)](objet-scheduler.md)
- [Daemon poller (poller)](objet-poller.md)
- [Daemon reactionner (reactionner)](objet-reactionner.md)
- [Daemon broker (broker)](objet-broker.md)
- [Daemon receiver (receiver)](objet-receiver.md)
- [Modulation de check (checkmodulation)](objet-checkmodulation.md)
- [Modulation de macros (macromodulation)](objet-macromodulation.md)
- [Modulation de résultat (resultmodulation)](objet-resultmodulation.md)
- [Modulation d'impact métier (businessimpactmodulation)](objet-businessimpactmodulation.md)
- [Informations étendues d'hôte (hostextinfo)](objet-hostextinfo.md)
- [Informations étendues de service (serviceextinfo)](objet-serviceextinfo.md)
- [Règle de découverte (discoveryrule)](objet-discoveryrule.md)
- [Exécution de découverte (discoveryrun)](objet-discoveryrun.md)

Les anciens noms `normal_check_interval`, `retry_check_interval`, `criticity` et `min_criticity` sont encore acceptés, à la place de `check_interval`, `retry_interval`, `business_impact` et `min_business_impact`. Dans `shinken.cfg`, `nagios_user`, `nagios_group` et `modulesdir` valent `shinken_user`, `shinken_group` et `modules_dir`.

Voir aussi le [glossaire](../../glossaire.md) et la [FAQ](../../faq.md).

Régénérer ces pages après une modification du code : `python doc/tools/gen_reference.py`.
