# Migrer depuis Shinken 2.4 (Python 2)

**Public :** administrateur de la supervision et exploitant système.

Ce guide décrit le remplacement d'une installation du projet d'origine
(`naparuba/shinken`, version 2.4.x, Python 2) par cette version, en Python 3, avec des
[conteneurs Podman](exploitation/01-installation.md) ou des
[paquets](exploitation/14-installation-native.md).

> **Attention au numéro de version.** Cette version s'appelle `2.4.3`, comme une ancienne
> version du projet d'origine. Les étiquettes git `2.4*` sont celles du projet d'origine,
> en Python 2.

## Ce qui ne change pas

- **Le langage de configuration** : objets, directives, modèles,
  `register 0`, héritage multiple et `+`, macros (`$USER1$`, `_VAR`),
  `duplicate_foreach`, expressions de groupes, `bp_rule`, dépendances,
  escalades, realms, périodes. Mais des erreurs que Shinken 2.4 ignorait
  [arrêtent maintenant l'arbiter](#des-erreurs-ignorées-sont-maintenant-refusées).
- **Les plugins** : même contrat, mêmes monitoring-plugins.
- **Les commandes externes** (même liste, plus l'alias
  `RESTART_PROCESS` envoyé par le bouton *Restart* de Thruk).
- **Les daemons** : mêmes rôles, mêmes fichiers `.ini`, mêmes ports (7768 à 7773,
  Livestatus 50000).
- **Livestatus** : même protocole pour Thruk et les outils compatibles.

## Ce qui change

| Sujet | Shinken 2.4 | Cette version | Conséquence |
|---|---|---|---|
| langage | Python 2 | Python 3.11 ou plus | les modules Python 2 ne se chargent pas |
| protocole entre daemons | `PUT`, pickle Python 2 | `POST`, pickle Python 3 | **aucune cohabitation** : tous les daemons changent en même temps |
| authentification des daemons | aucune | [secret partagé](exploitation/09-securite.md#secret-partagé) | le même fichier sur toutes les machines ; un script qui appelle un port de daemon doit l'envoyer |
| compte | root toléré | refusé | `user=` dans les `.ini`, ou lancer avec le compte `shinken` |
| TLS | `ca_cert` chargé, jamais vérifié | vérifié | vos certificats doivent venir de cette autorité |
| installation | paquets, `setup.py`, scripts init | image de conteneur, ou paquets avec unités systemd | |
| modules | `shinken install` depuis shinken.io | livrés avec le projet. `shinken install --local <dossier ou archive>` installe un paquet que vous avez déjà ; il n'y a plus de téléchargement | voir le [tableau des modules](#modules) |
| interface web | module `webui` / `webui2` | page d'état minimale ; Thruk recommandé | voir [interface web](admin/03-interface-web.md) |
| encodage des `.cfg` | latin-1 toléré | UTF-8 ; un fichier latin-1 est encore lu, avec un avertissement | le convertir |
| rechargement | `/etc/init.d/shinken reload` | `shinken-reload`, qui vérifie la configuration, puis redémarre l'arbiter | commandes `reload-shinken` et `restart-shinken` à reprendre |
| Livestatus | adresse et commandes ouvertes | même protocole ; le fichier fourni n'écoute que sur `127.0.0.1` ; `allowed_hosts` et `allow_commands` limitent l'accès | voir [connecter Thruk](thruk/02-connexion-livestatus.md) |
| triggers (`trigger`, fichiers `.trig`) | code Python 2 | code Python 3 | corriger ceux que la vérification refuse : `print(…)`, `except X as e`. Python 3.14 ne refuse pas `except X, e` : le chercher avec `grep` |
| `shinken-arbiter --migrate` | outil de conversion | supprimé | |

### Des erreurs ignorées sont maintenant refusées

Shinken 2.4 démarrait avec une plage `22:00-06:00` jamais valide, un contact à moitié
défini ou une dépendance vers un hôte absent. L'arbiter s'arrête maintenant, et donne
toutes les erreurs. Elles sont dans ces deux tableaux :
[ce qui est refusé](exploitation/06-mise-a-jour-retour-arriere.md#avant) et
[messages et corrections](exploitation/11-depannage.md#la-configuration-est-refusée).

### Des comportements ont changé

Les tableaux « ce qui change sans erreur » de la page
[mise à jour](exploitation/06-mise-a-jour-retour-arriere.md#avant) valent aussi pour vous.
Les quatre points qui surprennent le plus :

- **Apostrophes et guillemets disparaissent des mails.** Les caractères dangereux pour un
  shell sont retirés des sorties de plugins avant d'être mis dans une commande.
- **Les périodes suivent les règles de Nagios** : un jour défini remplace celui du modèle,
  et `exclude` s'hérite.
- **`!hôte` dans une règle métier est vraiment une négation.** Elle est `CRITICAL` quand
  l'hôte est `UP`, et `OK` quand il est `DOWN`. Avant, elle n'était jamais `OK`.
- **Une valeur changée dans la configuration l'emporte sur la rétention**, sauf si une
  commande externe l'avait modifiée.

### Modules

| Module Shinken 2.4 | Disponible ici | Équivalent ou action |
|---|---|---|
| `livestatus` | oui | module `livestatus` |
| `logstore-sqlite` | oui | module `logstore-sqlite` (historique de Livestatus) |
| `logstore-null` | oui | — |
| `pickle-retention-file-scheduler` / `retention-file` | oui | module `retention-pickle` (relit les anciens fichiers) |
| `named-pipe` | oui | module `named-pipe` |
| `webui`, `webui2` | non | Thruk via Livestatus ; page d'état `status-webui` |
| `graphite`, `influxdb` (perfdata) | non | voir [métriques](admin/27-metriques.md) |
| `retention-mongodb`, `retention-redis`, `mongodb` | non | `retention-pickle` |
| `simple-log` | non | journaux des daemons et historique Livestatus (`logstore-sqlite`) |
| `ws-arbiter`, `nsca` (receiver) | non | commandes externes par Livestatus ou `nagios.cmd` |
| `booster-nrpe` | non | `check_nrpe` classique |
| `hot-dependencies` | non | directive `parents` des hôtes. Les scripts qui écrivaient son fichier (`external_mapping.py`, `link_*_host_vm.py`, `dump_vmware_hosts.py`) sont retirés |
| autres modules tiers | non | à porter en Python 3 (voir [écrire un module](dev/ecrire-un-module.md)) |

Un module référencé mais absent ne bloque pas le démarrage : il produit
seulement l'avertissement `The module type <x> ... was not found in
modules!`, et **sa fonction manque**. Lisez donc tous les
avertissements de la vérification de configuration.

## Avant la bascule, sur l'ancienne installation

1. **Inventorier les modules** utilisés :

   ```bash
   grep -rh "^\s*modules" /etc/shinken/{arbiters,schedulers,brokers,receivers,pollers,reactionners}
   ```

   Pour chacun, trouver l'équivalent dans le tableau ci-dessus. Sans
   équivalent pour une fonction indispensable, ne migrez pas encore.

2. **Vérifier l'encodage** des fichiers de configuration et convertir ceux
   qui ne sont pas en UTF-8 :

   ```bash
   find /etc/shinken -name '*.cfg' -exec file -i {} + | grep -v 'utf-8\|us-ascii'
   iconv -f latin1 -t utf-8 fichier.cfg > fichier.cfg.new && mv fichier.cfg.new fichier.cfg
   ```

3. **Inventorier les plugins** appelés et vérifier leur présence dans
   l'image (monitoring-plugins, `check_nrpe`, scripts SNMP) ; les scripts
   maison iront dans `plugins-local/` :

   ```bash
   grep -rhoE '\$(USER1|NAGIOSPLUGINSDIR|PLUGINSDIR)\$/[A-Za-z0-9_.-]+' /etc/shinken | sort -u
   ```

4. **Sauvegarder** `/etc/shinken`, `/var/lib/shinken` (dont
   `retention.dat`, ou le fichier défini par votre module de rétention) et
   les scripts de plugins.

5. **Exporter** les acquittements et downtimes en cours (Thruk, ou
   Livestatus `GET downtimes` / `GET comments`) : ce sera le plan B si la
   reprise de rétention échoue.

## Préparer la nouvelle installation, en parallèle

6. Installer cette version sur un **autre serveur**, ou à côté avec
   d'autres ports.
7. Copier **votre** configuration dans `etc/` (ne pas partir de
   l'exemple du dépôt) puis adapter :
   - `etc/resource.d/` : chemins des plugins (`$USER1$` →
     `/usr/lib/nagios/plugins`, scripts maison → `$LOCALPLUGINSDIR$`) ;
   - définitions des daemons : adresse `localhost` (adaptée automatiquement
     en conteneur) ;
   - `daemons/*.ini` et `shinken.cfg` : partir de ceux du dépôt, et y reporter vos
     réglages ;
   - modules : remplacer les modules absents (tableau ci-dessus), activer
     `retention-pickle` sur le scheduler, `livestatus` + `logstore-sqlite`
     sur le broker ;
   - commandes `reload-shinken` / `restart-shinken` : reprendre celles de
     `etc/commands/` du dépôt ;
   - `command_file` dans `shinken.cfg` si des scripts écrivent dans
     `nagios.cmd`.
8. Régler `TZ` comme sur l'ancien serveur.
9. **Désactiver les notifications** sur la nouvelle instance pendant
   l'observation : `enable_notifications=0` dans `shinken.cfg`. Les gestionnaires
   d'événements agissent aussi : `enable_event_handlers=0`.
10. Vérifier la configuration (`check`) : zéro erreur, et chaque
    avertissement compris.
11. Démarrer et **comparer** pendant quelques jours les états des deux
    instances :

    ```bash
    printf 'GET services\nColumns: host_name description state\n\n' | nc -N 127.0.0.1 50000 | sort > etats-nouveau.txt
    ```

    Faites la même requête sur l'ancienne instance, puis `diff`. Les écarts viennent
    en général des plugins absents, du réseau depuis le poller ou du DNS.

## Bascule : tous les daemons en même temps

12. Arrêter **tous** les anciens daemons, de tous les realms, spares compris.
    Ne jamais laisser des daemons des deux versions se parler.
13. Arrêter la nouvelle instance, et copier l'ancien fichier de rétention dans ses
    données :

    ```bash
    podman-compose stop
    podman volume inspect shinken_shinken-data --format '{{.Mountpoint}}'
    # copier le fichier dans ce dossier sous le nom retention.dat
    # (podman unshare cp en rootless), propriétaire 10001
    ```

    Avec les paquets : `/var/lib/shinken/retention.dat`, propriétaire `shinken`.

    Le module `retention-pickle` relit ce fichier, textes accentués compris.
14. Réactiver les notifications et les gestionnaires d'événements, puis démarrer.
15. Contrôler :
    - les anciens downtimes et acquittements sont présents ; sinon les
      reposer à partir de l'export de l'étape 5 ;
    - aucune notification ne part pour un objet en downtime ou acquitté ;
    - une notification de test arrive
      ([notifications](admin/17-notifications.md#tester-lenvoi)) ;
    - Thruk pointe vers la nouvelle instance ;
    - `GET log` de Livestatus est alimenté.

## Depuis des paquets 2.4, sur la même machine

Une machine neuve est plus sûre : les distributions récentes n'ont plus Python 2. Pour
garder la machine, utilisez les conteneurs, qui laissent l'ancienne installation intacte.
Les paquets deb et rpm de ce projet portent en partie les **mêmes noms** (`shinken`,
`shinken-arbiter`…) : les installer remplacerait l'ancienne version, et vous perdriez le
retour arrière. Ce remplacement n'a pas été essayé.

```bash
# 1. sauvegarder
sudo tar czf shinken-2.4.tar.gz /etc/shinken /var/lib/shinken

# 2. arrêter les six daemons, et empêcher leur retour au prochain démarrage
sudo systemctl disable --now \
    shinken-{arbiter,scheduler,poller,reactionner,broker,receiver}

# 3. vérifier que les ports sont libres : aucune ligne ne doit s'afficher
ss -ltn | grep -E ':(776[89]|777[0-3]|50000)\b'
```

Les noms des services dépendent du paquet : `systemctl list-units 'shinken*'` les donne.
Laissez les anciens paquets installés jusqu'à la fin de la validation. Votre
configuration se copie depuis `/etc/shinken`, sans la modifier sur place.

## Retour arrière

Gardez l'ancienne installation **arrêtée mais intacte** (configuration,
rétention d'origine, paquets) pendant toute la période de validation.

1. Arrêter cette version : `podman-compose down` (sans `-v`), ou
   `sudo systemctl stop 'shinken-*.service'`.
2. Pour garder les acquittements, les downtimes et les commentaires posés depuis la
   bascule, copier le nouveau `retention.dat` à la place de l'ancien (gardez une copie de
   l'ancien), avec le compte de l'ancien Shinken comme propriétaire.
3. Redémarrer les anciens daemons ; réactiver leurs notifications.

Cette relecture a été essayée, avec Python 2.7 et le code 2.4 du projet d'origine : états,
acquittements, downtimes, commentaires et checks désactivés sont repris. Elle demande
`pickle_protocol 2` dans `retention-pickle.cfg`, la valeur par défaut. Les notifications de
début d'un downtime en cours peuvent partir une seconde fois. L'historique
(`livestatus.db`) n'a pas été essayé dans ce sens.

Définissez à l'avance les critères de retour arrière : notifications non
reçues, daemon qui redémarre en boucle, Livestatus indisponible plus de
quelques minutes, nombre anormal de services PENDING.
