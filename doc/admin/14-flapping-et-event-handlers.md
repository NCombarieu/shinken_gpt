# Flapping et event handlers

**Public :** administrateur de la supervision, niveau avancé.

## Flapping

Un objet *flappe* quand il change d'état trop souvent : un lien réseau
instable, un service qui redémarre en boucle. Sans protection, chaque
changement produirait une notification.

### Fonctionnement

Shinken mémorise les `flap_history` derniers états (20 par défaut,
`shinken.cfg`) et calcule le pourcentage de changements, en pondérant plus
fort les plus récents.

- Au-dessus du **seuil haut**, l'objet est déclaré en flapping : une
  notification *FLAPPINGSTART* est envoyée (option `f`), puis **les
  notifications de problème et de rétablissement sont suspendues**.
- Sous le **seuil bas**, le flapping s'arrête et une notification
  *FLAPPINGSTOP* est envoyée. Si l'objet est alors en panne, la notification du
  problème part aussi, puis ses rappels.

Le calcul ne commence qu'après 20 résultats. Après un redémarrage sans
rétention, un objet instable n'est donc pas détecté tout de suite.

| Directive | Où | Défaut |
|---|---|---|
| `flap_detection_enabled` | hôte, service, modèle | 1 |
| `low_flap_threshold` / `high_flap_threshold` | service | -1 = valeurs globales `low_service_flap_threshold` (20) et `high_service_flap_threshold` (30) |
| `low_flap_threshold` / `high_flap_threshold` | hôte | 25 et 50. `-1` = valeurs globales `low_host_flap_threshold` (20) et `high_host_flap_threshold` (30) |
| `flap_detection_options` | hôte (`o,d,u`), service (`o,w,c,u`) | tous les états |
| `enable_flap_detection` | `shinken.cfg` | 1 (interrupteur global) |

Un service qui flappe est un symptôme, pas un bruit : corrigez la cause ou
rendez le check plus tolérant (`max_check_attempts` plus élevé, modèles
`*_long` de `time_templates.cfg`).

### Services volatils

`is_volatile 1` (services seulement) est l'inverse : chaque résultat en
problème est traité comme un nouvel événement et notifié, sans phase SOFT. À
réserver aux checks qui remontent des événements ponctuels (alerte de sécurité,
trap SNMP reçu passivement).

Si plusieurs événements arrivent dans la même seconde, l'historique les garde tous, mais
les messages n'annoncent que les derniers. Un problème suivi aussitôt de sa fin peut n'en
envoyer aucun.

## Event handlers (auto-remédiation)

Un *event handler* est une commande lancée automatiquement quand l'état d'un
objet change : redémarrer un service, vider un cache, ouvrir un ticket. Il est
exécuté par le **reactionner**.

### Quand est-il lancé

- au premier résultat en problème (état SOFT) ;
- à chaque nouvelle tentative en état SOFT ;
- au passage en HARD ;
- au retour à OK.

Il **n'est pas** lancé :

- quand un problème HARD change de gravité (WARNING vers CRITICAL) ;
- pendant un downtime (`no_event_handlers_during_downtimes=1` dans le
  `shinken.cfg` fourni ; sans cette ligne, il l'est) ;
- si `event_handler_enabled` vaut 0, ce que règlent `generic-host` et
  `generic-service` : mettez-le à 1 dans l'objet ;
- si `enable_event_handlers=0` dans `shinken.cfg`.

Chaque lancement est écrit dans l'historique :
`SERVICE EVENT HANDLER: srv-web-01;HTTP;CRITICAL;SOFT;2;relancer-apache`.
Un code retour différent de 0, ou un dépassement de `event_handler_timeout`
(30 secondes), est écrit avec la sortie du script dans `schedulerd.log` :
`Service event handler of 'srv-web-01/HTTP' raised an error (exit code=1): '…'`.
Terminez donc le script par `exit 0` quand il n'avait rien à faire. S'il laisse
un programme en arrière-plan, redirigez ses sorties
(`commande >/dev/null 2>&1 &`).

### Exemple : redémarrer un service web à la 2e tentative

Le script reçoit l'état, le type d'état et le numéro de tentative, et décide
lui-même s'il agit :

```
define command {
    command_name    relancer-apache
    command_line    $LOCALPLUGINSDIR$/relancer_apache.sh $SERVICESTATE$ $SERVICESTATETYPE$ $SERVICEATTEMPT$ $HOSTADDRESS$
}

define service {
    use                     generic-service
    host_name               srv-web-01
    service_description     HTTP
    check_command           check_http!/
    event_handler           relancer-apache
    event_handler_enabled   1
}
```

```bash
#!/bin/sh
# plugins-local/relancer_apache.sh <état> <type> <tentative> <adresse>
state=$1; state_type=$2; attempt=$3; address=$4
# Agir une seule fois : à la 2e tentative SOFT en CRITICAL.
if [ "$state" = "CRITICAL" ] && [ "$state_type" = "SOFT" ] && [ "$attempt" = "2" ]; then
    ssh -i /etc/shinken/ssh_keys/id_ed25519 -o BatchMode=yes \
        -o StrictHostKeyChecking=accept-new supervision@"$address" relancer-apache
fi
exit 0
```

Côté serveur supervisé, la clé SSH est restreinte à cette seule action
(`command=` dans `authorized_keys`, voir la [recette SSH](recettes/linux-ssh.md)).

> **Attention** — Un event handler s'exécute avec les droits du compte
> `shinken`, dans le conteneur reactionner : déposez-y les scripts
> (`plugins-local/` est monté dans le poller et le reactionner) et limitez
> ce qu'ils peuvent faire à distance.

### Event handler global

`global_host_event_handler` et `global_service_event_handler`
(`shinken.cfg`) désignent une commande lancée pour les objets qui n'ont pas
leur propre event handler, par exemple pour journaliser les pannes dans un
outil externe. Elle ne concerne que les objets avec `event_handler_enabled 1`.

Dans `shinken.cfg` :

```
global_service_event_handler=journaliser-panne
```

Puis la commande, et un service qui l'utilise :

```
define command {
    command_name    journaliser-panne
    command_line    $LOCALPLUGINSDIR$/journaliser_panne.sh "$HOSTNAME$" "$SERVICEDESC$" "$SERVICESTATE$" "$SERVICESTATETYPE$"
}

define service {
    use                     generic-service
    host_name               srv-web-01
    service_description     Charge
    check_command           check_nrpe!check_load
    event_handler_enabled   1
}
```

Pour les hôtes, il faut une autre commande : elle n'a que les macros `$HOST…$`.

## Garder une trace d'un problème

### Snapshots

Un *snapshot* est une commande lancée pendant un problème pour en garder une trace : la
liste des processus d'un serveur dont la mémoire est pleine, par exemple. Elle part au
résultat d'un check, dès l'état SOFT, même pendant un downtime. Comme un event handler,
elle est lancée par le reactionner, avec la limite `event_handler_timeout`.

| Directive (hôte ou service) | Rôle | Défaut |
|---|---|---|
| `snapshot_enabled` | 1 = lancer la commande | 0 |
| `snapshot_command` | la commande | rien |
| `snapshot_criteria` | états concernés | `d,u` (hôte), `w,c,u` (service) |
| `snapshot_interval` | minutes, au minimum, entre deux lancements | 5 |
| `snapshot_period` | période où la commande peut partir | toujours |

```
define command {
    command_name    photo-processus
    command_line    $LOCALPLUGINSDIR$/photo_processus.sh "$HOSTNAME$" "$HOSTADDRESS$"
}

define service {
    use                     generic-service
    host_name               srv-web-01
    service_description     Mémoire
    check_command           check_nrpe!check_mem
    snapshot_enabled        1
    snapshot_command        photo-processus
    snapshot_criteria       c
    snapshot_interval       30
}
```

> **Attention** — Shinken ne garde pas la sortie de la commande : aucun module livré ne
> l'enregistre. Le script doit l'écrire lui-même dans un fichier.

```bash
#!/bin/sh
# plugins-local/photo_processus.sh <hôte> <adresse>
dossier=/var/lib/shinken/snapshots
mkdir -p "$dossier"
find "$dossier" -name '*.txt' -mtime +30 -delete
ssh -i /etc/shinken/ssh_keys/id_photo -o BatchMode=yes \
    -o StrictHostKeyChecking=accept-new supervision@"$2" 'ps aux' \
    > "$dossier/$1-$(date +%Y%m%d-%H%M%S).txt"
```

Côté serveur supervisé, limitez cette clé à `ps aux`, comme ci-dessus.

L'historique contient chaque lancement
(`SERVICE SNAPSHOT: srv-web-01;Mémoire;CRITICAL;SOFT;1;photo-processus`) et
`schedulerd.log` chaque échec (`Service snapshot of 'srv-web-01/Mémoire' raised an error …`).

### Changements de texte (`stalking_options`)

Un check peut rester OK et changer de texte : « RAID OK » devient « RAID OK, disque 3
lent ». `stalking_options` écrit chaque nouveau texte dans `schedulerd.log`, pour les états
donnés (`o`, `w`, `c`, `u`) :

```
define service {
    use                     generic-service
    host_name               srv-bdd-01
    service_description     Contrôleur RAID
    check_command           check_nrpe!check_raid
    stalking_options        o,w,c,u
}
```

```
Stalking Contrôleur RAID: RAID OK, disque 3 lent
```

- La ligne ne dit pas le nom de l'hôte, et n'est ni dans Thruk ni dans Livestatus.
- Un texte qui contient une mesure change à chaque check : une ligne chaque fois.
- Ne l'utilisez pas sur un hôte : dans cette version, Shinken y écrit l'inverse, les textes
  qui n'ont **pas** changé.
