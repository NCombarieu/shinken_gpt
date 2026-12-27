# Notifications par e-mail

**Public :** administrateur de la supervision, niveau avancé.

## La chaîne complète

```
hôte/service en problème HARD
  └─► contacts et contact_groups de l'objet
        └─► notificationways du contact (période, états)
              └─► commande de notification (notify-service-by-email…)
                    └─► exécutée par le reactionner : notify_by_email.py
                          └─► relais SMTP de votre organisation ─► boîte du contact
```

Si un maillon manque, aucun message ne part. Les conteneurs n'embarquent pas
de serveur de messagerie : **un relais SMTP est obligatoire**.

## Configurer le relais SMTP

Les paramètres sont des macros de `etc/resource.d/notifications.cfg` :

```
$SMTP_HOST$=smtp.example.com
$SMTP_PORT$=25
$MAIL_FROM$=shinken@example.com
```

| Macro | Valeur |
|---|---|
| `$SMTP_HOST$` | nom ou adresse du relais, joignable depuis le conteneur reactionner |
| `$SMTP_PORT$` | 25 (relais interne, en clair ou STARTTLS), 587 (soumission authentifiée), 465 (SMTPS) |
| `$MAIL_FROM$` | adresse d'expéditeur ; elle doit être acceptée par le relais (SPF, domaine autorisé) |

Les commandes `notify-host-by-email`, `notify-service-by-email`,
`detailled-host-by-email` et `detailled-service-by-email`
(`etc/commands/`) utilisent ces macros. Rechargez la configuration après
modification.

### Relais avec authentification et chiffrement

Le script `notify_by_email.py` accepte :

| Option | Effet |
|---|---|
| `-S`, `--smtp-server` | relais SMTP : `nom`, `nom:port` ou `[adresse IPv6]:port` |
| `--smtp-port` | port ; l'emporte sur celui de `-S`. 25 par défaut, 465 avec `--smtp-ssl` |
| `--smtp-starttls` | chiffrement STARTTLS après connexion, certificat vérifié |
| `--smtp-ssl` | connexion chiffrée dès le départ (port 465), certificat vérifié |
| `--smtp-timeout` | délai réseau, 30 secondes par défaut |
| `--smtp-user` | compte d'authentification |
| `--smtp-password-file` | fichier contenant le mot de passe |
| `-s`, `--sender` | expéditeur |
| `-f txt\|html` | format du message |
| `-p`, `--prefix` | texte ajouté au début du sujet |
| `-t`, `--test` | envoie un message d'essai |

Le certificat du relais est vérifié avec les autorités de l'image. Une autorité
interne s'ajoute dans une
[image dérivée](16-ecrire-un-plugin.md#besoin-dun-paquet-supplémentaire).

Ajoutez les options nécessaires à la `command_line` des quatre commandes,
par exemple :

```
... -S $SMTP_HOST$ --smtp-port $SMTP_PORT$ --smtp-starttls --smtp-user supervision@example.com --smtp-password-file /run/secrets/smtp_password ...
```

(avec `$SMTP_PORT$=587`).

Le mot de passe se place dans un **fichier** (secret Podman monté dans le
conteneur reactionner), jamais dans une macro : une macro apparaît dans la
ligne de commande, donc dans la liste des processus et les journaux. Voir
[configuration du déploiement](../exploitation/02-configuration.md).

## Qui reçoit quoi

Un contact reçoit une notification si **toutes** ces conditions sont
réunies :

| Côté objet (hôte ou service) | Côté contact (ou son notificationway) |
|---|---|
| `notifications_enabled 1` | `host_notifications_enabled` / `service_notifications_enabled` à 1 |
| dans `notification_period` | dans `host_notification_period` / `service_notification_period` |
| état présent dans `notification_options` | état présent dans `host_notification_options` / `service_notification_options` |
| le contact est dans `contacts` ou un de ses `contact_groups` | `business_impact` de l'objet ≥ `min_business_impact` du contact |
| problème non acquitté, hors downtime, pas en flapping | — |

Options d'états :

| Lettre | Hôte | Service |
|---|---|---|
| `d` | DOWN | — |
| `u` | UNREACHABLE | UNKNOWN |
| `w` | — | WARNING |
| `c` | — | CRITICAL |
| `r` | rétablissement (UP) | rétablissement (OK) |
| `f` | début et fin de flapping | idem |
| `s` | début et fin de downtime | idem |
| `n` | aucune notification | idem |

Pour un contact, `s` dans `host_notification_options` vaut aussi pour les
downtimes de services. Dans `service_notification_options`, elle ne vaut que
pour ceux-ci.

Un service n'est pas notifié tant que son **hôte** est DOWN ou en downtime.
Le retour à la normale n'est annoncé qu'aux contacts qui ont reçu le problème.

### Quand une notification est bloquée

Tant que **personne** n'a reçu un problème, Shinken essaie de nouveau. Un
blocage retarde l'alerte, il ne la fait pas perdre, même avec
`notification_interval 0`. Un rappel bloqué suit la même règle.

| Ce qui bloque | Quand la notification part, si le problème est toujours là |
|---|---|
| hors de la `notification_period` de l'objet | au début de la plage suivante |
| aucun contact ne peut la recevoir (hors de sa période, désactivé, en downtime) | quand l'un d'eux le peut, à 5 minutes près |
| hôte DOWN, [dépendance](13-dependances-escalades.md), downtime, acquittement, flapping, notifications désactivées | au premier résultat de check reçu après la fin du blocage. Le résultat d'un check lancé avant le retour de l'hôte ne compte pas |

Le dernier cas évite les fausses alertes : après le redémarrage d'un serveur, le
dernier résultat de ses services date souvent de l'arrêt. Shinken attend donc le
check suivant, même s'il n'a lieu qu'une fois par jour. Pour une réponse plus
rapide, [forcez un check](03-interface-web.md#actions-depuis-thruk).

Il n'attend pas toujours :

| Situation | Attente maximale |
|---|---|
| aucun check actif n'est prévu : check passif, checks désactivés, hors de la `check_period` | 30 minutes après la fin du blocage (ou `notification_interval`, s'il est plus court) |
| le check prévu ne donne rien : poller arrêté | 30 minutes après l'heure de ce check |

Un hôte qui perd souvent un seul ping bloque ses services quelques secondes à chaque
fois :

- **sans check actif prévu**, l'attente ne recommence pas à chaque coupure. Pour un
  message qui devrait déjà être parti, le temps passé sans blocage est additionné, et le
  message part quand il atteint 30 minutes ;
- **avec un check prévu**, le message attend son résultat. Un service vérifié
  une fois par jour n'a alors qu'un rappel par jour, même avec
  `notification_interval 60`. Pour des rappels plus fréquents, réduisez son
  `check_interval`.

> **Attention** — Un seul contact suffit : un problème reçu par l'astreinte à
> 20 h n'est pas envoyé une seconde fois à l'ouverture de la période d'un autre
> **contact**. Celui-ci n'aura que le rappel suivant, s'il tombe dans sa période.
> Avec un rappel toutes les 24 heures, une panne de 20 h n'est **jamais**
> signalée à un contact limité à `workhours`. Limitez plutôt la
> `notification_period` de l'objet, ou réduisez son `notification_interval`.

## Modes de notification (`notificationway`)

Un contact peut avoir plusieurs modes : e-mail en journée, SMS la nuit pour
les seuls problèmes critiques…

```
define notificationway {
    notificationway_name            email-heures-ouvrees
    host_notification_period        workhours
    service_notification_period     workhours
    host_notification_options       d,u,r
    service_notification_options    w,c,r
    host_notification_commands      notify-host-by-email
    service_notification_commands   notify-service-by-email
}

define contact {
    use                 generic-contact
    contact_name        jdupont
    email               jeanne.dupont@example.com
    notificationways    email-heures-ouvrees
}
```

Le mode `detailled-email` ajoute au message des macros personnalisées de
l'objet (procédure de résolution, impact métier) :

| Texte | Hôte | Service |
|---|---|---|
| Description | `_DETAILLEDDESC` | `_DETAILLEDDESC` |
| Impact | `_IMPACT` | `_IMPACT` |
| Actions à mener | — | `_FIXACTIONS` |

Avant, la description d'un service s'appelait `_DETAILLEDESC`, avec un seul « D » au
milieu. Les deux noms fonctionnent, pour les hôtes comme pour les services :
définissez l'un ou l'autre.

Il ne concerne que les objets dont `business_impact` vaut au moins 1
(`min_business_impact` du mode ; un hôte ou un service vaut 2 par défaut).

## Rythme et regroupement

| Directive (hôte ou service) | Effet |
|---|---|
| `notification_interval` | minutes entre deux rappels tant que le problème dure (1440 = 24 heures dans les modèles fournis ; `0` = ni rappel, ni escalade) |
| `first_notification_delay` | minutes d'attente avant le premier message, comptées depuis l'état HARD, et non depuis le premier échec comme Nagios (laisse le temps à une auto-réparation) |
| `escalations` | autres destinataires si le problème dure (voir [escalades](13-dependances-escalades.md#escalades)) |

Un problème qui change de gravité (WARNING vers CRITICAL, ou l'inverse) est
notifié de nouveau, même avec `notification_interval 0`. Exception : un problème confirmé
qui passe UNKNOWN (un service) ou UNREACHABLE (un hôte) ne donne ni notification ni ligne
dans l'historique. S'il redevient ensuite ce qu'il était, rien ne part non plus.

## Tester l'envoi

1. Envoyer un message d'essai depuis le reactionner, sans passer par Shinken
   (mêmes options que dans vos commandes) :

   ```bash
   podman-compose exec reactionner /usr/local/lib/shinken/libexec/notify_by_email.py \
     -t -S smtp.example.com --smtp-port 25 -s shinken@example.com -r admin@example.com
   ```

   La réponse est `Mail sent to …`, ou la cause de l'échec.

2. Envoyer une vraie notification sans attendre de panne, par Livestatus (voir
   [`nc -N`](26-livestatus.md#interroger-à-la-main)) :

   ```bash
   printf 'COMMAND [%s] SEND_CUSTOM_SVC_NOTIFICATION;localhost;Charge;0;admin;Test de notification\n\n' \
       "$(date +%s)" | nc -N 127.0.0.1 50000
   ```

   Elle part aux contacts du service, si les notifications sont permises à ce
   moment. Options (à la place du `0`, à additionner) : `1` = aussi les contacts
   des escalades, `2` = forcer, même hors période ou notifications désactivées.

3. Chercher le résultat dans le journal du **scheduler** : c'est lui qui écrit
   l'envoi et l'échec d'une notification.

   ```bash
   podman-compose exec scheduler grep -i notification /var/log/shinken/schedulerd.log | tail
   ```

| Ligne du journal | Signification |
|---|---|
| `SERVICE NOTIFICATION: admin;localhost;Charge;CRITICAL;notify-service-by-email;…` | la notification est prête pour le reactionner. Si le problème finit avant qu'il ne la prenne (une à deux secondes), elle ne part pas, et l'annonce du retour à la normale non plus |
| `The notification command 'notify-service-by-email' for contact 'admin' and service 'localhost/Charge' raised an error (exit code=2): '… Failed to send notification to admin@example.com via smtp.example.com: …'` | le script a échoué ; la cause est à la fin |
| `The notification command '…' for contact 'admin' and service '…' timed out after 30 seconds` | délai `notification_timeout` dépassé |
| `The custom notification of 'admin' for '…' is not sent: …` | notification de test bloquée ; la raison est donnée |
| aucune ligne | une condition de [qui reçoit quoi](#qui-reçoit-quoi) n'est pas remplie |

> **Attention** — Une notification en échec n'est **pas** renvoyée : le contact
> n'a que le rappel suivant (`notification_interval`). Surveillez le relais
> SMTP comme un service, avec `check_tcp!25`, et prévoyez un second canal pour
> l'astreinte.

## Autres canaux

Tout programme peut servir de commande de notification : il reçoit les
macros en arguments (`$CONTACTPAGER$`, `$SERVICEOUTPUT$`…). Pour un SMS, un
webhook de messagerie instantanée ou un outil de ticket, écrivez un script
dans `plugins-local/` (voir [écrire un plugin](16-ecrire-un-plugin.md)) et
déclarez une commande :

```
define command {
    command_name    notify-service-by-webhook
    command_line    $LOCALPLUGINSDIR$/notify_webhook.py --type "$NOTIFICATIONTYPE$" --host "$HOSTNAME$" --service "$SERVICEDESC$" --state "$SERVICESTATE$" --output "$SERVICEOUTPUT$"
}

define command {
    command_name    notify-host-by-webhook
    command_line    $LOCALPLUGINSDIR$/notify_webhook.py --type "$NOTIFICATIONTYPE$" --host "$HOSTNAME$" --state "$HOSTSTATE$" --output "$HOSTOUTPUT$"
}
```

Le destinataire est souvent un programme (outil de ticket, salon de discussion), et non une
personne. Déclarez-le comme un contact à part, avec ses propres règles, puis ajoutez-le aux
`contacts` ou à un groupe :

```
define contact {
    contact_name                    outil-tickets
    alias                           Ouvre un ticket par problème
    host_notification_period        24x7
    service_notification_period     24x7
    host_notification_options       d,r
    service_notification_options    c,r
    host_notification_commands      notify-host-by-webhook
    service_notification_commands   notify-service-by-webhook
    min_business_impact             3
}
```

Il ne reçoit ici que les pannes, et leur fin, des objets dont le `business_impact` vaut au
moins 3. Le programme est lancé à chaque rappel : `$NOTIFICATIONTYPE$` vaut `PROBLEM`, et
`$SERVICEPROBLEMID$` ou `$HOSTPROBLEMID$` ne change pas pendant le même problème.

Mettez chaque macro entre guillemets doubles : une sortie contient des espaces.
Les caractères dangereux en sont déjà retirés (voir
[macros](11-macros.md#sorties-de-plugins-et-sécurité)). Le script doit rendre
0 en cas de succès, un autre code sinon : l'échec est alors visible dans le
journal du scheduler. Il s'exécute dans le conteneur reactionner : l'URL du
webhook doit y être joignable.

Les commandes `notify-*-by-xmpp` d'`etc/commands/` demandent le paquet Python
`xmpppy`, absent de l'image.
