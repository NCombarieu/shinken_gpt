# Configuration d'exemple de Shinken

Ce dossier est une configuration **d'exemple**, neutre, qui démarre telle
quelle : un seul hôte supervisé (`localhost`, le serveur Shinken), un contact
`admin` et un compte de consultation `guest`. Il est monté en lecture seule sur
`/etc/shinken` dans les conteneurs.

**Avec des conteneurs ou les paquets, c'est cette configuration qui démarre.** Les noms
de fichiers n'ont pas d'importance pour les objets : Shinken lit tous les `.cfg` des
dossiers nommés par `cfg_dir` dans `shinken.cfg`, par ordre alphabétique.

Avant une mise en service, au minimum :

1. remplacer l'adresse et le mot de passe du contact `admin`
   (`contacts/admin.cfg`), supprimer ou modifier `contacts/guest.cfg` ;
2. renseigner le relais SMTP (`resource.d/notifications.cfg`) ;
3. remplacer les valeurs d'exemple de `resource.d/` (communauté SNMP,
   comptes techniques) ;
4. si des machines autres que celle-ci doivent interroger Livestatus, régler `host` et
   `allowed_hosts` (`modules/livestatus.cfg`) ;
5. ajouter vos hôtes et services (voir `hosts/exemples.cfg`,
   `services/exemples.cfg` et
   [doc/admin/01-demarrage-rapide.md](../doc/admin/01-demarrage-rapide.md)).

Pour un déploiement réel, conservez votre configuration dans un dépôt git
**privé** (elle contient des adresses et des identifiants) et montez-la à la
place de ce dossier.

Après chaque modification, vérifiez puis rechargez : voir
[opérations courantes](../doc/exploitation/03-operations-courantes.md). Une erreur empêche
l'arbiter de démarrer ; `shinken-reload` garde alors la configuration qui tourne.

## Le secret partagé n'est pas ici

Les daemons s'authentifient avec un fichier `shared_secret`. Il est créé tout seul dans le
volume des conteneurs, ou dans `/etc/shinken` par les paquets. S'il se trouve dans ce
dossier, git l'ignore : **ne l'ajoutez jamais à un dépôt**. Voir
[sécurité](../doc/exploitation/09-securite.md#secret-partagé).

## Contenu

| Dossier ou fichier | Contenu |
|---|---|
| `shinken.cfg` | Fichier principal lu par l'arbiter : dossiers chargés et paramètres globaux. |
| `hosts/` | Hôtes supervisés (`define host`). `exemples.cfg` : modèles commentés. |
| `services/` | Services (`define service`). `exemples.cfg` : modèles commentés. |
| `hostgroups/`, `servicegroups/`, `contactgroups/` | Groupes. `contactgroups/exemples.cfg` : groupe d'astreinte commenté. |
| `contacts/` | Personnes notifiées et comptes de consultation. |
| `templates/` | Modèles (`generic-host`, `generic-service`, `generic-contact`, fréquences de check). |
| `commands/` | Commandes de check, de notification et de rechargement. |
| `timeperiods/` | Périodes de temps (`24x7`, `workhours`, jours fériés). |
| `notificationways/` | Modes de notification des contacts (e-mail). |
| `escalations/`, `dependencies/` | Escalades et dépendances (exemples commentés). |
| `resource.d/` | Macros globales : chemins des plugins, relais SMTP, identifiants techniques. |
| `realms/` | Realms (supervision distribuée). |
| `packs/` | Packs de configuration ajoutés à la main. |
| `modules/` | Définition des modules (Livestatus, rétention, WebUI…). |
| `arbiters/`, `schedulers/`, `pollers/`, `reactionners/`, `brokers/`, `receivers/` | Déclaration des daemons et des modules qu'ils chargent. |
| `daemons/*.ini` | Paramètres de lancement de chaque daemon (port, secret, TLS, journaux, répertoires). L'arbiter n'en a pas : ses réglages sont dans `shinken.cfg`. |
| `certs/`, `ssh_keys/` | Certificats et clés : **jamais versionnés** (voir les README). |
| `discovery/` | Règles de l'outil de découverte réseau. |
| `grafana/` | Tableau de bord de la pile de métriques expérimentale. **Pas pour la production** : Shinken n'y écrit rien (voir [métriques](../doc/admin/27-metriques.md)). |

Référence complète : [doc/README.md](../doc/README.md).
