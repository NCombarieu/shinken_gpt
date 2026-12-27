# Lire l'interface web

**Public :** administrateur de la supervision, niveau simple.

Shinken n'embarque pas d'interface web complète. Deux possibilités :

| Interface | Ce qu'elle offre | Accès par défaut |
|---|---|---|
| **Page d'état intégrée** (module `status-webui` du broker) | Tableau en lecture seule des hôtes et services, API JSON. Aucune action possible, aucune authentification. | `http://127.0.0.1:8081/` sur le serveur |
| **Thruk** (logiciel séparé, recommandé) | Interface complète : vues par problème, historique, acquittements, downtimes, forçage de checks, rapports. | à installer, se connecte à Livestatus (port 50000) |

## La page d'état intégrée

Elle est publiée sur l'hôte en `127.0.0.1:8081` (port 8080 dans le
conteneur broker) :

| URL | Contenu |
|---|---|
| `/` | tableau HTML des hôtes et services |
| `/api/status` | le même contenu en JSON, pour des scripts |
| `/healthz` | code 200 et `ok` si un scheduler a envoyé des données depuis moins de 5 minutes ; sinon code 503 et la raison |

Elle ne publie que l'état et quelques champs des hôtes et services : ni macros
personnalisées, ni commandes, ni contacts. Elle n'a **aucune
authentification** : qui atteint le port voit tous les hôtes, leur adresse et
les sorties des plugins.

Quand un scheduler est arrêté, la page garde ses hôtes et ses services avec leur
**dernier état connu**. Après une minute, un bandeau rouge le dit : `No news from
the scheduler scheduler-master for 75 seconds about 12 hosts and 40 services`. Si
le bandeau ajoute `It works, but with other hosts`, l'arbiter a donné d'autres hôtes à
ce scheduler, et plus personne ne contrôle ceux-là.

Dans `/api/status`, les dates sont en secondes depuis 1970 :

| Clé | Contenu |
|---|---|
| `schedulers` | `last_news` : la date des dernières données de chaque scheduler |
| `without_news` | les lignes du bandeau rouge : `scheduler`, `last_news`, et le nombre de `hosts` et de `services` qui ne sont plus à jour. Vide quand tout va bien : c'est la clé à surveiller. |

Pour la consulter depuis votre poste, passez par un tunnel SSH
(`ssh -L 8081:127.0.0.1:8081 serveur-supervision`) ou par un reverse proxy
avec authentification (voir [exposition sécurisée](../exploitation/10-reverse-proxy-tls.md)).

## Brancher Thruk

> **Note** — Cette section résume le branchement. L'installation complète
> de Thruk en conteneur, les comptes, les droits et le dépannage sont dans
> la partie [Thruk](../thruk/README.md).

[Thruk](https://www.thruk.org) est une interface web compatible Nagios qui
interroge Shinken par le protocole **Livestatus** (module `livestatus` du
broker, port TCP 50000). Il s'installe à côté de Shinken : paquets officiels
pour Debian, Ubuntu et RHEL (voir le site de Thruk), ou image conteneur.

### 1. Vérifier que Livestatus répond

```bash
printf 'GET status\nColumns: program_version\n\n' | nc -N 127.0.0.1 50000
```

(`-N` dépend de la version de `nc` : voir
[Livestatus](26-livestatus.md#interroger-à-la-main).) Sans `nc` :

```bash
podman-compose exec broker shinken-healthcheck --quiet
```

### 2. Déclarer Shinken comme backend de Thruk

Dans `thruk_local.conf` (par exemple `/etc/thruk/thruk_local.conf`) :

```
<Component Thruk::Backend>
    <peer>
        name   = Shinken
        type   = livestatus
        <options>
            peer = 127.0.0.1:50000
        </options>
    </peer>
</Component>
```

Si Thruk tourne dans un conteneur relié au réseau Podman de Shinken,
utilisez `peer = broker:50000`. Le réseau doit être choisi **à la création**
du conteneur Thruk (`--network shinken_default` avec podman-compose,
`--network shinken` avec les quadlets) : en mode rootless, il ne peut
généralement pas être ajouté après coup.

### 3. Comptes et droits

Thruk gère ses propres comptes (fichier `htpasswd` de Thruk). Deux règles :

1. **Le login Thruk doit être identique à un `contact_name` Shinken.**
   Thruk ne montre à un utilisateur que les hôtes et services dont il
   est contact (directement ou par un groupe). Un login sans contact
   correspondant voit une interface **vide**, sans message d'erreur.
2. Les droits d'administration de Thruk (envoyer des commandes, voir la
   configuration) se règlent dans le `cgi.cfg` de Thruk, par exemple
   `authorized_for_all_services=admin` et
   `authorized_for_all_service_commands=admin`.

Pour qu'un utilisateur ait accès sans recevoir de notification, créez un
contact sans notification (modèle : `etc/contacts/guest.cfg`).

## Lire une page de détail

Sur la page d'un service, Thruk affiche notamment :

| Champ | Signification |
|---|---|
| *Current Status* | OK, WARNING, CRITICAL, UNKNOWN (UP, DOWN, UNREACHABLE pour un hôte), et depuis combien de temps. |
| *Status Information* | la ligne de texte renvoyée par le plugin. |
| *Performance Data* | les mesures chiffrées (perfdata). |
| *Current Attempt* | par exemple `2/3 (SOFT state)` : problème pas encore confirmé (voir [concepts](02-concepts.md)). |
| *Last Check Time* / *Next Scheduled Check* | dernier check et prochain prévu. |
| *Is This Service Flapping?* | état de la détection du flapping. |
| *In Scheduled Downtime?* | maintenance en cours. |

Les vues les plus utiles au quotidien :

- *Problems → Service Problems / Host Problems* : seulement ce qui ne va
  pas, avec le filtre *Unhandled* pour masquer ce qui est déjà acquitté ou
  en maintenance ;
- *Tactical Overview* : synthèse chiffrée ;
- *Event Log* et *Notifications* : historique (fourni par le module
  `logstore-sqlite`, voir [Livestatus](26-livestatus.md)).

### Ajouter un lien, une icône, un nom lisible

Ces directives d'un hôte ou d'un service ne changent rien à la supervision : elles aident
celui qui lit la page.

| Directive | Ce qu'elle donne à l'interface |
|---|---|
| `notes` | une note libre |
| `notes_url` | l'adresse d'une procédure |
| `action_url` | l'adresse d'une autre page : courbes, console d'administration |
| `icon_image` | le nom d'une image, que l'interface cherche dans son propre dossier d'images |
| `display_name` | un nom lisible. Le nom de l'objet reste celui des commandes et de l'historique |

```
define host {
    use             generic-host
    host_name       srv-bdd-01
    display_name    Base de données des commandes
    notes           Redémarrage sur accord de l'équipe commandes
    notes_url       https://wiki.example.com/supervision/$HOSTNAME$
    action_url      https://courbes.example.com/hote?nom=$HOSTNAME$
    icon_image      base-de-donnees.png
}
```

Les macros simples, comme `$HOSTNAME$`, sont remplacées : une seule ligne dans un modèle
donne à chaque hôte sa propre page. Elles ne sont pas encodées : évitez `$SERVICEDESC$` dans
une adresse si le nom contient des espaces ou des accents. Dans un message de notification,
la procédure est `$HOSTNOTESURL$` ou `$SERVICENOTESURL$`.

## Actions depuis Thruk

Depuis la page d'un hôte ou d'un service, le panneau *Commands* permet de :

- **forcer un check** (*Re-schedule the next check*), utile pour ne pas attendre le
  premier check d'un nouvel objet ;
- **acquitter** et **planifier un downtime** (voir
  [la page dédiée](04-acquitter-et-planifier-un-downtime.md)) ;
- désactiver temporairement les checks ou les notifications.

Le bouton *Restart the monitoring process* (page *Process Info*) recharge la
configuration : il exécute la commande `restart-shinken`
(`etc/commands/restart-shinken.cfg`). Elle vérifie d'abord la configuration.
Si elle contient une erreur, rien n'est redémarré et l'ancienne reste en
service : Thruk n'affiche rien, les erreurs sont dans le journal de l'arbiter
(`podman-compose exec arbiter tail -30 /var/log/shinken/arbiterd.log`).

> **Note** — Thruk masque la ligne de commande exacte des checks aux
> utilisateurs sans rôle de configuration. Pour l'afficher à tous :
> `show_full_commandline = 2` dans `thruk_local.conf`.
