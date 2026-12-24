# Thruk : connecter Thruk à Shinken

**Public :** exploitant système.

Thruk ne parle pas aux daemons Shinken : il interroge le **module
Livestatus du broker**, sur le port TCP **50000**. Connecter Thruk, c'est
donc (1) lui permettre de joindre ce port, (2) le déclarer comme backend.

## 1. Le chemin réseau

### Cas recommandé : même réseau Podman

Le conteneur Thruk est attaché au réseau privé des conteneurs Shinken et
joint le broker **par son nom** :

| Déploiement de Shinken | Réseau | Nom du broker sur ce réseau |
|---|---|---|
| quadlets fournis (`deploy/quadlet/`) | `shinken` | `broker` (ou `shinken-broker`) |
| `podman-compose` (`compose.yaml`, projet `shinken`) | `shinken_default` | `broker` |
| conteneurs gérés par un outil (Puppet…) | celui que l'outil crée | nom ou alias déclaré |

Pour connaître le réseau et les noms réels :

```bash
podman network ls
podman inspect shinken-broker --format '{{range $n, $v := .NetworkSettings.Networks}}{{$n}} {{$v.Aliases}}{{"\n"}}{{end}}'
```

> **Attention** — En Podman rootless, le réseau d'un conteneur se choisit
> **à sa création** (`--network`, ou `Network=` du quadlet). Avec le mode
> réseau par défaut (pasta), `podman network connect` sur un conteneur
> existant échoue ou n'a pas d'effet : il faut **recréer** le conteneur
> Thruk. Son volume nommé conserve comptes et réglages.

Avantages : le port 50000 n'a pas besoin d'être publié sur l'hôte, et
Livestatus (qui n'a pas d'authentification) reste invisible hors du
réseau des conteneurs.

### Autre cas : Thruk installé sur l'hôte (paquet)

Thruk installé par paquet sur le serveur lui-même joint Livestatus par le
port publié sur l'hôte : `127.0.0.1:50000`. `compose.yaml` et les quadlets fournis le
publient (`SHINKEN_LIVESTATUS_PORT` dans `.env` pour en changer).

Avec les [paquets](../exploitation/14-installation-native.md) de Shinken, Livestatus
écoute aussi sur `127.0.0.1:50000` : rien à régler si Thruk est sur la même machine.

### Thruk sur une autre machine

À éviter : Livestatus n'a ni chiffrement ni authentification. Si c'est
indispensable, faites passer le flux par un tunnel SSH ou un tunnel TLS
authentifié (stunnel, `socat` avec certificats) et restreignez la source
avec `allowed_hosts`.

### Limiter l'accès à Livestatus

Dans `etc/modules/livestatus.cfg` :

| Directive | Effet |
|---|---|
| `host` | adresse d'écoute, `127.0.0.1` dans le fichier fourni. Avec les paquets, mettez l'adresse de la machine, ou `0.0.0.0`, si Thruk est ailleurs. Dans un conteneur, elle est remplacée au démarrage par `0.0.0.0` (variable `SHINKEN_LIVESTATUS_HOST`), et c'est la publication du port qui limite l'accès. |
| `allowed_hosts` | adresses ou réseaux qui peuvent se connecter ; pas de nom. Gardez `127.0.0.1`, utilisée par le test de santé. |
| `allow_commands 0` | lecture seule. Les acquittements, downtimes et checks forcés demandés dans Thruk n'ont **plus d'effet**, mais Thruk affiche quand même `Commands successfully submitted`, parfois après 10 s. Le refus n'est écrit que dans `brokerd.log`. |

Exemple pour des conteneurs : seul le réseau de Shinken et de Thruk peut se connecter.

```bash
podman network inspect shinken --format '{{range .Subnets}}{{.Subnet}} {{end}}'
```

```
    allowed_hosts   127.0.0.1, 10.89.0.0/24
```

Après un changement, rechargez la configuration (`shinken-reload`), **puis** redémarrez le
broker : il ne charge ses modules qu'une fois. Dans l'autre ordre, il peut garder les anciens
réglages, et rien ne le dit. Livestatus répond de nouveau en une minute environ. Une valeur
fausse empêche le module de démarrer : `brokerd.log` dit laquelle. Une connexion refusée laisse
`Connection attempt from illegal ip address` dans le même journal, une commande refusée
`Command from … refused, allow_commands is 0`.

## 2. Déclarer le backend

Un fichier dans `thruk_local.d/`, monté en lecture seule (voir
[le conteneur](01-conteneur.md)) :

```
# Les dates affichées et saisies. Le conteneur est en UTC, et la variable TZ n'y change rien
server_timezone = Europe/Paris

<Component Thruk::Backend>
  <peer>
    name   = shinken
    type   = livestatus
    <options>
      peer = broker:50000
    </options>
  </peer>
</Component>
```

| Champ | Rôle |
|---|---|
| `name` | nom affiché dans Thruk (sélecteur de backends, colonne *Site*) |
| `type = livestatus` | protocole Livestatus, en TCP ici |
| `peer` | `<nom ou adresse>:<port>` vu **depuis le conteneur Thruk** |

Si OMD a laissé un backend local vers son propre moteur (fichier
`thruk_local.conf` d'origine), retirez-le ou désactivez le moteur
(`omd config set CORE none`) : sinon Thruk affiche un second backend en
erreur.

Redémarrez Thruk pour prendre en compte le fichier :

```bash
podman exec omd-thruk su - demo -c 'omd reload apache'
```

Si vous avez modifié sur l'hôte un fichier monté seul, redémarrez plutôt le conteneur : la
plupart des éditeurs créent un nouveau fichier, et le conteneur garde l'ancien.

## 3. Tester, du plus bas au plus haut

**a. Livestatus répond, vu du broker :**

```bash
podman exec shinken-broker shinken-healthcheck --quiet && echo OK
```

**b. Le port est joignable, vu de Thruk :**

```bash
podman exec omd-thruk getent hosts broker
podman exec omd-thruk timeout 5 bash -c \
  'exec 3<>/dev/tcp/broker/50000; printf "GET status\nColumns: program_version\n\n" >&3; head -1 <&3'
```

La seconde commande doit afficher la version du programme (par exemple
`2.4.3`).

- `Name or service not known` : pas sur le même réseau, ou mauvais nom.
- `Connection refused` : le module Livestatus n'est pas chargé, ou écoute ailleurs.
  Lisez `/var/log/shinken/brokerd.log`.
- Pas d'erreur et pas de réponse : `allowed_hosts` refuse l'adresse de Thruk.

Livestatus ferme la connexion après sa réponse, sauf si la requête contient
`KeepAlive: on`. Un script qui envoie plusieurs requêtes sur la même connexion doit
ajouter cet en-tête à chacune.

Avec Thruk sur l'hôte : `printf 'GET status\n\n' | nc -N 127.0.0.1 50000`. L'option
`-N` ferme l'envoi à la fin ; avec le `nc` traditionnel, elle s'appelle `-q 1`.

**c. Thruk voit le backend :** dans Thruk, menu *Config Tool* ou icône des
backends en haut de page : le backend `shinken` doit être vert. En ligne
de commande :

```bash
podman exec omd-thruk su - demo -c 'thruk -l'
```

**d. Un compte voit des objets :** se connecter avec un compte qui est
contact Shinken (voir [comptes et droits](03-comptes-et-droits.md)). Un
compte qui n'est pas contact voit une interface **vide**, sans erreur.

## Ce qui transite par Livestatus

| Thruk fait… | Requête Livestatus |
|---|---|
| afficher les hôtes, services, problèmes | `GET hosts`, `GET services`, avec `Filter: contacts >= <login>` pour un compte sans rôle |
| afficher l'historique, les rapports de disponibilité | `GET log` (module `logstore-sqlite`, voir [Livestatus](../admin/26-livestatus.md#historique--logstore-sqlite)) |
| forcer un check, acquitter, poser un downtime | `COMMAND [horodatage] …` (commande externe) |
| *Restart the monitoring process* | `COMMAND … RESTART_PROCESS` → l'arbiter exécute `restart-shinken`, qui vérifie d'abord la configuration. Si elle a des erreurs, il ne redémarre pas et les écrit dans son journal. |

Les commandes partent du broker vers l'arbiter puis le scheduler : voir
[comment un check est exécuté](../admin/05-execution-des-checks.md#le-check-passif).
Il faut une à quelques secondes avant que leur effet soit visible. Après un acquittement, un
downtime ou un check forcé, Thruk attend cet effet, 10 secondes au plus. Il attend ces 10
secondes pour rien dans deux cas, avec Shinken comme avec Naemon : un downtime flexible sur
un hôte UP, et la suppression d'un downtime sur deux du même objet.

Ce que Thruk 3 ne fait pas avec Shinken :

- *Launch Event Handler* : la page répond que la commande est réservée aux backends Shinken,
  même avec Shinken. Envoyez `LAUNCH_HOST_EVENT_HANDLER` ou `LAUNCH_SVC_EVENT_HANDLER`
  [par Livestatus](../admin/26-livestatus.md#envoyer-une-commande) ;
- *Status Map* et *Alert Histogram* n'existent plus dans Thruk 3 ; *Config Tool* ne sait pas
  modifier la configuration de Shinken.

## Pages propres à Shinken

Thruk a des pages pour les moteurs Shinken : problèmes racines et leur nombre d'impacts
(*Root Problems*), vue métier par criticité (*Business View*), lien *View Impacts* sur un
hôte ou un service en panne. OMD ne les active pas avec un moteur distant. Dans un fichier
de `thruk_local.d/` :

```
enable_shinken_features = 1
```

et dans le playbook drop-in, une fois le site créé :

```yaml
    - shell: su - {{ SITENAME }} -c 'thruk plugin enable shinken_features || true'
```

Le nombre d'impacts vient des colonnes `impacts` et `source_problems` de Livestatus, où un
service s'écrit `<hôte>/<service>`.

## Plusieurs Shinken, un seul Thruk

Thruk sait agréger plusieurs backends : déclarez un `<peer>` par instance
Shinken (un par broker, chacun avec son `name`). Le sélecteur de backends
permet ensuite de filtrer.

## Gros parc

Essai avec 2 000 hôtes et 10 000 services, sur une machine très chargée : les pages de 100
lignes s'affichent en 1 à 6 s, 1 000 services en 6 s. Une page qui montre tout
(*entries: all*, grille de tous les groupes, export JSON des 10 000 services) peut dépasser
40 s ; Apache la coupe alors, avec une erreur 500. Deux caches d'OMD, essayés avec Shinken :

- **LMD** garde les états en mémoire : les mêmes pages s'affichent en 0,5 à 3 s, la grille
  en 12 s. L'effet d'une commande peut apparaître quelques secondes plus tard. Dans un
  fichier de `thruk_local.d/` :

  ```
  use_lmd_core = 1
  lmd_core_bin = /omd/sites/demo/bin/lmd
  ```

  Redémarrez ensuite le conteneur ;
- le **logcache** de Thruk copie l'historique dans une base MySQL, pour les rapports sur une
  longue durée. Activez `MYSQL` dans OMD, créez la base, donnez son adresse dans `logcache`,
  puis lancez `thruk logcache import` une fois, et `thruk logcache update` par cron. Le socket
  du site s'écrit `mysql://<compte>:<mot de passe>@/omd/sites/demo/tmp/run/mysqld/mysqld.sock/<base>`.

Un rapport de disponibilité porte sur 1 000 objets au plus (`report_max_objects` de Thruk).

## Suite

[3. Comptes et droits](03-comptes-et-droits.md)
