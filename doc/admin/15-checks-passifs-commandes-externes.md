# Checks passifs et commandes externes

**Public :** administrateur de la supervision, niveau avancé.

## Commandes externes

Une commande externe est un ordre donné à Shinken de l'extérieur : forcer un
check, acquitter, poser un downtime, soumettre un résultat passif, désactiver
les notifications… Elle a toujours la forme :

```
[<horodatage Unix>] NOM_DE_LA_COMMANDE;argument1;argument2;...
```

La liste complète, compatible avec celle de Nagios, est dans la
[référence des commandes externes](reference/commandes-externes.md).

### Trois façons de les envoyer

| Canal | Pour qui | Comment |
|---|---|---|
| **Thruk** | les opérateurs | boutons des pages de détail |
| **Livestatus** (TCP 50000 sur le broker) | scripts, outils | `COMMAND [horodatage] NOM;args` suivi d'une ligne vide |
| **Tube nommé `nagios.cmd`** | scripts hérités de Nagios | écrire la ligne dans le fichier |

Exemple Livestatus depuis le serveur :

```bash
printf 'COMMAND [%s] SCHEDULE_FORCED_SVC_CHECK;srv-web-01;HTTP;%s\n\n' \
    "$(date +%s)" "$(date +%s)" | nc -N 127.0.0.1 50000
```

> **Note** — Sans `-N`, `nc` attend sans fin après une commande. Selon la
> version de `nc` installée, l'option change : voir
> [interroger à la main](26-livestatus.md#interroger-à-la-main).

Pour envoyer beaucoup de commandes, ouvrez **une seule** connexion et écrivez-les l'une
après l'autre, chacune suivie d'une ligne vide. Une connexion neuve coûte environ 45 ms à sa
première commande. Essai sur une machine de 4 cœurs virtuels : 5 000 résultats passifs
envoyés en 1 s dans une connexion, tous traités 6 s après. Par `nagios.cmd`, 5 s.

### Activer `nagios.cmd`

Le tube nommé est fourni par le module `named-pipe`, chargé par l'arbiter. Le
plus simple est de décommenter dans `etc/shinken.cfg` :

```
command_file=/var/lib/shinken/nagios.cmd
```

L'arbiter charge alors le module automatiquement au démarrage et crée le tube
dans le volume de données. Écriture depuis le serveur :

```bash
podman-compose exec arbiter sh -c \
  'printf "[%s] DISABLE_NOTIFICATIONS\n" "$(date +%s)" > /var/lib/shinken/nagios.cmd'
```

- Le tube est créé dans le conteneur arbiter. Un script qui tourne sur le
  serveur hôte doit donc passer par `podman-compose exec arbiter`, ou utiliser
  Livestatus, plus simple à atteindre.
- Seuls l'utilisateur et le groupe `shinken` peuvent y écrire (droits `0660`).
- Un script qui supprime ou remplace le tube ne l'arrête plus : le module le
  rouvre et l'écrit dans le journal de l'arbiter.
- Un rechargement arrête l'arbiter quelques secondes, et le tube disparaît. Les commandes
  déjà écrites ne sont pas perdues. Avant d'écrire, un script teste donc `[ -p nagios.cmd ]`
  et recommence plus tard : sinon `>` crée un fichier ordinaire, que l'arbiter efface en
  démarrant. Un script qui écrit encore pendant l'arrêt reçoit l'erreur `Broken pipe` : ses
  dernières lignes sont à renvoyer.

### Vérifier qu'une commande est arrivée

Ni Livestatus ni le tube ne disent si la commande a eu un effet. Cherchez dans
deux journaux :

```bash
# l'arbiter a-t-il reçu la commande ?
podman-compose exec arbiter grep 'EXTERNAL COMMAND' /var/log/shinken/arbiterd.log | tail
# l'arbiter ou le scheduler l'a-t-il refusée ?
podman-compose exec arbiter tail /var/log/shinken/arbiterd.log
podman-compose exec scheduler tail /var/log/shinken/schedulerd.log
```

| Message | Cause |
|---|---|
| rien dans le journal de l'arbiter | commande refusée par Livestatus (`allow_commands 0`), broker non relié à l'arbiter, ou ligne vide finale oubliée |
| `The external commands are refused: check_external_commands is 0…` | toutes les commandes sont interdites (voir [plus bas](#interdire-toutes-les-commandes)) |
| `Malformed external command '…'` | horodatage absent, nombre attendu, date invalide |
| `Unknown external command '…'` | nom mal écrit |
| `… but the host could not be found! It was …` / `… but the service could not be found! It was …` | nom d'hôte ou de service inconnu ; le nom de la commande est à la fin. Pour la même commande et le même nom, une ligne par heure au plus, avec le nombre des autres : `(and 59 others since the last warning)` |
| `The external command '…' is ignored: it has a missing argument, or the name of an unknown object` | argument oublié, commande, période, groupe ou contact inconnu |
| `The external command '…' is not supported by Shinken, it does nothing` | commande Nagios sans équivalent (voir ci-dessous) |

Les commandes reçues par Livestatus sont aussi écrites dans le journal du
broker, avec l'adresse du client et l'utilisateur annoncé par Thruk.

Si aucun scheduler ne gère l'hôte pour le moment (scheduler arrêté, pas encore
remplacé), la commande attend son retour dans la mémoire de l'arbiter.

### Commandes sans effet

| Commande | Que faire à la place |
|---|---|
| `SHUTDOWN_PROGRAM` | arrêter les conteneurs ou les services |
| `PROCESS_FILE` | envoyer les lignes une par une |
| `READ_STATE_INFORMATION` | redémarrer le scheduler : il relit la rétention |
| `ENABLE_FAILURE_PREDICTION`, `DISABLE_FAILURE_PREDICTION` | rien : la fonction n'existe pas |

Deux autres particularités :

- `CHANGE_HOST_CHECK_COMMAND`, `CHANGE_SVC_CHECK_COMMAND` et les
  `CHANGE_*_EVENT_HANDLER` prennent le **nom** d'une commande déclarée, sans
  arguments : `check_tcp` est accepté, `check_tcp!22` est refusé. Ces
  changements sont conservés au redémarrage (voir
  [rétention](25-retention.md)).
- `ADD_SIMPLE_POLLER` est refusée, sauf avec `allow_add_simple_poller=1` dans
  `shinken.cfg` : elle désigne une machine à laquelle Shinken enverra des
  commandes à exécuter, mots de passe compris.

### Interdire toutes les commandes

Mettez `check_external_commands=0` dans `shinken.cfg`. L'arbiter et les
schedulers refusent alors **toutes** les commandes externes, d'où qu'elles
viennent (Livestatus, tube, receiver, module), **résultats passifs compris**.
Thruk ne peut plus ni acquitter, ni poser un downtime, ni forcer un check, et ne
reçoit pas d'erreur. Le journal contient une seule fois :

```
The external commands are refused: check_external_commands is 0 in the configuration.
```

Pour ne bloquer que Livestatus, mettez `allow_commands 0` dans son module.

### Sécurité

Livestatus et `nagios.cmd` n'ont **aucune authentification** : quiconque
peut s'y connecter peut tout faire, y compris `RESTART_PROGRAM`. Le port
50000 n'est publié que sur `127.0.0.1`. Si d'autres conteneurs ou machines
partagent le réseau, limitez les clients (`allowed_hosts`) ou interdisez les
commandes (`allow_commands 0`) : voir [Livestatus](26-livestatus.md) et
[sécurité](../exploitation/09-securite.md).

## Checks passifs

Un check passif est un résultat **soumis** à Shinken au lieu d'être mesuré
par lui : sauvegarde nocturne qui signale sa fin, application qui rapporte
ses erreurs, équipement injoignable directement.

### 1. Déclarer le service

```
define service {
    use                     generic-service
    host_name               srv-bdd-01
    service_description     Sauvegarde nocturne
    active_checks_enabled   0
    passive_checks_enabled  1
    max_check_attempts      1
    check_freshness         1
    freshness_threshold     93600
    check_command           check_dummy!2!Aucun résultat de sauvegarde depuis 26 h
}
```

- `active_checks_enabled 0` : Shinken ne lance rien de lui-même ;
- `max_check_attempts 1` : un résultat en échec est notifié tout de suite,
  sans attendre un second résultat ;
- `check_freshness` / `freshness_threshold` (secondes) : si aucun résultat
  n'arrive pendant 26 h, Shinken exécute `check_command` — ici le service
  passe CRITICAL avec un message explicite. Sans cela, un script de
  sauvegarde qui ne tourne plus du tout passerait inaperçu. La fraîcheur ne
  concerne que les objets sans checks actifs, et ne joue que pendant leur
  `check_period`. Le journal du scheduler contient alors `The results of … are
  stale by <retard après le seuil> (threshold=<seuil>)`, ou `… has no result
  yet`.

> **Note** — Un service qui n'a encore **jamais** reçu de résultat reste PENDING.
> Il est périmé quand `freshness_threshold` est écoulé depuis sa création (le
> scheduler garde cette date dans la [rétention](25-retention.md)). Soumettez un
> premier résultat à la main pour partir d'un état connu et vérifier le circuit.

### 2. Soumettre le résultat

À la fin du script de sauvegarde :

```bash
code=0; texte="Sauvegarde OK, 42 Go en 37 min"
printf 'COMMAND [%s] PROCESS_SERVICE_CHECK_RESULT;srv-bdd-01;Sauvegarde nocturne;%s;%s|taille=42GB duree=2220s\n\n' \
    "$(date +%s)" "$code" "$texte" | nc -N 127.0.0.1 50000
```

(À lancer sur le serveur Shinken ; depuis une autre machine, voir plus bas.)

Format : `PROCESS_SERVICE_CHECK_RESULT;<hôte>;<service>;<code 0-3>;<sortie>|<perfdata>`.
Pour un hôte : `PROCESS_HOST_CHECK_RESULT;<hôte>;<code>;<sortie>` ; le code est
un état, comme dans Nagios et dans le formulaire de Thruk : 0 = UP, tout autre
code = DOWN. Attention avec le code retour d'un plugin : 1 y veut dire WARNING,
qui est UP pour un check actif d'hôte. Envoyez alors 0.

Gardez les horloges à l'heure (NTP), car l'horodatage compte :

- plus ancien que le dernier résultat connu : le résultat est ignoré ;
- dans le futur : il est remplacé par l'heure actuelle.

Le journal du scheduler contient `A passive result of … is ignored` ou `A
passive result of … comes from the future`, une fois par heure et par objet.

### 3. Soumettre depuis une autre machine

Le port Livestatus n'est publié que sur `127.0.0.1` : ne l'ouvrez pas au
réseau. Faites passer le résultat par SSH, avec une clé qui ne permet rien
d'autre. Sur le serveur Shinken, dans `~/.ssh/authorized_keys` du compte dédié
(une seule ligne) :

```
command="nc -N 127.0.0.1 50000",restrict ssh-ed25519 AAAA... sauvegarde@srv-bdd-01
```

Sur la machine sauvegardée :

```bash
printf 'COMMAND [%s] PROCESS_SERVICE_CHECK_RESULT;srv-bdd-01;Sauvegarde nocturne;0;Sauvegarde OK\n\n' \
    "$(date +%s)" | ssh -i ~/.ssh/id_shinken resultats@supervision.example.com
```

Cette clé donne accès à **toutes** les requêtes et commandes Livestatus, pas
seulement aux résultats : ne la donnez qu'à des machines de confiance.

### Résultats pour des objets inconnus

Par défaut, un résultat passif pour un hôte ou un service non déclaré est
ignoré, avec un avertissement dans le journal. La directive
`accept_passive_unknown_check_results 1` le fait remonter aux modules du
broker, sans créer d'objet. Elle se met dans la définition de l'arbiter ou du
receiver pour un hôte inconnu, et du scheduler (`etc/schedulers/`) pour un
service inconnu. Aucun module fourni n'utilise ces messages.

## Le receiver

Le daemon **receiver** est prévu pour recevoir des données de l'extérieur
via ses modules (NSCA, API web). Aucun module de réception n'est livré dans
cette version : utilisez Livestatus ou `nagios.cmd` comme décrit ci-dessus.
Voir le [guide de migration](../migration-depuis-shinken-master.md) si votre
installation actuelle utilise NSCA ou `ws-arbiter`.
