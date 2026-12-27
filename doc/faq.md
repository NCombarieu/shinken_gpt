# Questions fréquentes

### Pourquoi mon nouvel hôte reste-t-il PENDING ?

Le premier check d'un nouvel objet est placé au hasard dans les 5 premières minutes.
Forcez un check depuis Thruk, ou attendez. Si cela dure, voir le
[dépannage](exploitation/11-depannage.md#un-hôte-ou-un-service-reste-pending).

### J'ai modifié un fichier `.cfg` et rien ne change.

La configuration n'est relue qu'au redémarrage de l'arbiter. Lancez
`podman-compose exec arbiter shinken-reload` (ou `sudo shinken-reload` avec les
paquets) : il vérifie d'abord la configuration, et ne redémarre rien si elle a
une erreur. Le bouton *Restart* de Thruk fait de même, mais n'affiche pas
l'erreur : elle est dans `arbiterd.log`.

### Où est le message d'erreur ?

Dans le journal du daemon qui fait le travail, dans `/var/log/shinken/` :

| Problème | Journal |
|---|---|
| la configuration est refusée | `arbiterd.log` |
| un check ou une notification échoue | `schedulerd.log`, pas celui du poller ni du reactionner |
| Thruk ou la page d'état ne répond pas | `brokerd.log` |

Voir [lire les journaux](exploitation/08-logs.md).

### Où mettre mon script de check ?

Dans `plugins-local/`, exécutable (`chmod 755`), puis dans une commande
`$LOCALPLUGINSDIR$/mon_script.sh`. Voir
[écrire un plugin](admin/16-ecrire-un-plugin.md).

### Mon plugin marche sur le serveur mais pas dans Shinken.

Il s'exécute dans le conteneur poller, sous l'utilisateur `shinken`, avec le
réseau et le DNS du conteneur. Testez-le avec
`podman-compose exec poller …`.

### Pourquoi ne reçois-je aucun e-mail ?

Il faut un relais SMTP (`etc/resource.d/notifications.cfg`), un problème en
état HARD, un contact destinataire, et ni acquittement ni downtime. Si l'envoi a
échoué, la raison est dans `schedulerd.log`, et l'e-mail n'est pas renvoyé. Voir
[notifications](admin/17-notifications.md).

### Le contact d'une escalade reçoit l'alerte, mais plus le contact habituel.

C'est normal : une escalade **remplace** les destinataires. Ajoutez le contact
habituel à l'escalade pour prévenir les deux. Voir
[escalades](admin/13-dependances-escalades.md).

### Mon site a un certificat invalide et le check HTTPS reste OK.

`check_https` ne vérifie pas le certificat. Utilisez `check_https_verified`, voir
[vérifier le certificat](admin/recettes/http-tls.md#3-vérifier-le-certificat).

### Thruk n'affiche aucun hôte.

Le login Thruk doit être identique à un `contact_name` Shinken, contact des
objets. Voir [interface web](admin/03-interface-web.md#3-comptes-et-droits).

### Les acquittements disparaissent après un redémarrage.

Le module de rétention doit être actif sur le scheduler et le volume de
données conservé. Voir [rétention](admin/25-retention.md).

### Comment superviser l'hôte Podman lui-même ?

Les services fournis « Charge » et « Disque racine » mesurent déjà la charge de l'hôte et
le système de fichiers qui contient les conteneurs. Pour le reste (autres disques, mémoire,
programmes), supervisez l'hôte comme un serveur distant (SSH ou NRPE) à l'adresse
`host.containers.internal`.

### Le ping ne fonctionne pas.

Le poller a besoin de la capacité `NET_RAW` (fournie avec Podman), et la machine doit
[autoriser les pings](exploitation/01-installation.md#préparer-un-podman-sans-root) d'un
Podman sans root. Pour un hôte qui filtre l'ICMP, utilisez
`check_command check_tcp!<port>`.

### Puis-je garder mes fichiers de configuration Nagios ou Shinken 2.4 ?

Oui, le format est le même. Convertissez-les en UTF-8 et suivez le
[guide de migration](migration-depuis-shinken-master.md).

### Un nom de service avec parenthèses fait refuser toute la configuration.

Les caractères `` ` ~ ! $ % ^ & * " | ' < > ? , ( ) = `` sont interdits dans
les noms : `CPU (SSH)` → `CPU via SSH`.

### Comment voir la ligne de commande réellement exécutée ?

Dans Thruk, page du service (*Check Command*, avec
`show_full_commandline = 2`), ou en remplaçant les macros à la main (voir
[macros](admin/11-macros.md)).

### Comment désactiver toutes les notifications pendant une intervention globale ?

Commande externe `DISABLE_NOTIFICATIONS` (puis `ENABLE_NOTIFICATIONS`), ou
un downtime sur les hôtes concernés. Sans `ENABLE_NOTIFICATIONS`, elles restent
coupées même après un redémarrage. Voir
[commandes externes](admin/15-checks-passifs-commandes-externes.md).

### Comment exposer l'interface sur Internet ?

Jamais directement : un reverse proxy HTTPS avec authentification devant la
page d'état ou Thruk, Livestatus restant sur `127.0.0.1`. Voir
[reverse proxy TLS](exploitation/10-reverse-proxy-tls.md).

### `shinken install` répond « shinken.io does not exist any more ».

Le dépôt en ligne de modules et de packs n'existe plus. La commande installe
seulement un paquet déjà présent sur la machine :
`shinken install --local <dossier ou archive>`. Sur Debian 12, dont le Python est trop
ancien pour ouvrir une archive tar sans risque, décompressez-la et donnez le dossier.
Dans les conteneurs, dont les fichiers sont en lecture seule, copiez les packs à la main
dans `etc/packs/`. Un module écrit pour Python 2 doit d'abord être porté.

### Les triggers (`.trig`) sont-ils pris en charge ?

Oui, avec `triggers_dir=<dossier>` dans `shinken.cfg` et `trigger_name` sur l'hôte
ou le service. Ils sont déconseillés : un trigger est du code Python exécuté **dans**
le scheduler, et un trigger lent bloque toute la supervision. Préférez une
[business rule](admin/21-business-rules.md) ou un plugin.
