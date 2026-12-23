# Acquitter un problème et planifier un downtime

**Public :** administrateur de la supervision, niveau simple.

## Acquitter un problème

Acquitter (*acknowledge*) signifie « ce problème est pris en charge » :

- les rappels de notification s'arrêtent ;
- les contacts reçoivent une notification d'acquittement (si demandé), ce
  qui évite que deux personnes traitent le même incident ;
- le problème disparaît des vues *Unhandled* de Thruk.

L'acquittement n'est possible que sur un objet **en problème** : sur un
service OK, la commande est ignorée sans message.

### Depuis Thruk

Page du service → *Acknowledge this service problem*, puis :

| Option | Effet |
|---|---|
| *Sticky Acknowledgement* | l'acquittement reste valable tant que l'objet n'est pas revenu à OK, même s'il passe de WARNING à CRITICAL. Sinon il est levé au premier changement d'état. |
| *Send Notification* | prévient les contacts que le problème est pris en charge. |
| *Persistent Comment* | conserve le commentaire après la fin de l'acquittement. |
| *Comment* | votre texte : qui, pourquoi, ticket associé. |

### En ligne de commande

Les commandes passent par Livestatus (port 50000). Exemple avec un petit
script Python (aucune dépendance) :

```bash
python3 - <<'EOF'
import socket, time
now = int(time.time())
cmd = ("COMMAND [%d] ACKNOWLEDGE_SVC_PROBLEM;srv-web-01;HTTP;2;1;1;"
       "jdupont;Incident en cours, ticket 1234\n\n" % now)
s = socket.create_connection(("127.0.0.1", 50000), timeout=5)
s.sendall(cmd.encode())
s.close()
EOF
```

Format : `ACKNOWLEDGE_SVC_PROBLEM;<hôte>;<service>;<sticky>;<notifier>;<persistant>;<auteur>;<commentaire>`
— `sticky` vaut 2 (collant) ou 0. Pour un hôte :
`ACKNOWLEDGE_HOST_PROBLEM;<hôte>;<sticky>;<notifier>;<persistant>;<auteur>;<commentaire>`.

Lever un acquittement : `REMOVE_SVC_ACKNOWLEDGEMENT;<hôte>;<service>` ou
`REMOVE_HOST_ACKNOWLEDGEMENT;<hôte>`.

Pour un acquittement qui se lève tout seul à une date donnée, utilisez
`ACKNOWLEDGE_SVC_PROBLEM_EXPIRE;<hôte>;<service>;<sticky>;<notifier>;<persistant>;<date de fin>;<auteur>;<commentaire>`
(ou `ACKNOWLEDGE_HOST_PROBLEM_EXPIRE`, sans le service). Si le problème dure
encore à cette date, les rappels reprennent au résultat de check suivant.

> **Note** — Livestatus ne répond rien à une commande acceptée ou ignorée. Si
> rien ne change, voyez
> [vérifier qu'une commande est arrivée](15-checks-passifs-commandes-externes.md#vérifier-quune-commande-est-arrivée).

## Planifier un downtime (maintenance)

Un downtime déclare une période de maintenance. L'objet continue d'être
vérifié, mais **aucune notification de problème ni de retour à la normale**
n'est envoyée pendant la période.

- Un downtime posé sur un **hôte** arrête aussi les notifications de ses
  services.
- Les contacts reçoivent une notification de début et de fin de downtime si
  `s` figure dans les options de notification de l'objet et du contact.
- Les [event handlers](14-flapping-et-event-handlers.md) ne sont pas lancés
  pendant un downtime (`no_event_handlers_during_downtimes=1` dans le
  `shinken.cfg` fourni).
- Si le problème existe encore à la fin du downtime, il est notifié au
  résultat de check suivant. Un check passif n'en a peut-être pas : l'attente est
  alors [limitée à 30 minutes](17-notifications.md#quand-une-notification-est-bloquée).
  Avec un downtime de l'hôte, un problème de service que les contacts ont déjà
  reçu garde le rythme de ses rappels ; le premier attend lui aussi un résultat.

### Depuis Thruk

Page de l'hôte ou du service → *Schedule downtime*. Pour un hôte, *Schedule
downtime for all services on this host* pose en plus un downtime sur chaque
service : utile pour que Thruk affiche aussi les services en maintenance.

| Option | Effet |
|---|---|
| *Start / End Time* | bornes de la fenêtre. |
| *Type : Fixed* | le downtime couvre exactement la fenêtre. |
| *Type : Flexible* | le downtime commence quand un problème passe en état HARD dans la fenêtre, et dure *Duration*. |
| *Comment* | motif de l'intervention. |

### En ligne de commande

```bash
python3 - <<'EOF'
import socket, time
start = int(time.time())
end = start + 2 * 3600          # 2 heures
cmd = ("COMMAND [%d] SCHEDULE_SVC_DOWNTIME;srv-web-01;HTTP;%d;%d;1;0;7200;"
       "jdupont;Mise à jour applicative\n\n" % (start, start, end))
s = socket.create_connection(("127.0.0.1", 50000), timeout=5)
s.sendall(cmd.encode())
s.close()
EOF
```

Format : `SCHEDULE_SVC_DOWNTIME;<hôte>;<service>;<début>;<fin>;<fixe 1|0>;<id déclencheur>;<durée s>;<auteur>;<commentaire>`
(dates en secondes depuis le 1er janvier 1970, `date +%s`).

| Commande | Portée |
|---|---|
| `SCHEDULE_HOST_DOWNTIME;<hôte>;…` | l'hôte seul |
| `SCHEDULE_HOST_SVC_DOWNTIME;<hôte>;…` | tous les services de l'hôte |
| `SCHEDULE_HOSTGROUP_HOST_DOWNTIME;<groupe>;…` | tous les hôtes d'un groupe |
| `SCHEDULE_AND_PROPAGATE_HOST_DOWNTIME;<hôte>;…` | l'hôte et tous les hôtes placés derrière lui (`parents`), à tous les niveaux |
| `SCHEDULE_AND_PROPAGATE_TRIGGERED_HOST_DOWNTIME;<hôte>;…` | idem, les downtimes des enfants étant déclenchés par celui de l'hôte |
| `SCHEDULE_CONTACT_DOWNTIME;<contact>;<début>;<fin>;<auteur>;<commentaire>` | un contact : il ne reçoit aucune notification pendant la période |
| `DEL_SVC_DOWNTIME;<id>` / `DEL_HOST_DOWNTIME;<id>` | supprime un downtime (identifiant visible dans Thruk) |

Un numéro ne désigne qu'un downtime, même avec plusieurs schedulers. C'est pareil pour les
commentaires (`DEL_HOST_COMMENT;<id>`, `DEL_SVC_COMMENT;<id>`), sauf ceux qui ont été posés
avant une [mise à jour](../exploitation/06-mise-a-jour-retour-arriere.md#avant) depuis une
version ancienne : ils ont de petits numéros, que deux schedulers peuvent avoir tous les deux.

La liste complète est dans la [référence des commandes externes](reference/commandes-externes.md).

### Downtime flexible ou déclenché

- Un downtime **flexible** démarre quand l'objet est en problème **HARD**
  pendant la fenêtre, et dure `<durée>`. Si le problème est déjà là, il démarre
  dès le début de la fenêtre. Sans problème, il disparaît à la fin de la
  fenêtre.
- Un downtime **déclenché** (`<id déclencheur>` différent de 0) démarre en
  même temps que le downtime indiqué et dure `<durée>`. Si l'autre est déjà en
  cours, il démarre tout de suite. Les deux objets doivent être gérés par le
  même scheduler. Sinon, il ne démarre jamais, et le journal du scheduler
  contient `The downtime of … will never start`.
- Supprimer le downtime déclencheur supprime aussi ceux qu'il déclenche.

### Plusieurs downtimes en même temps

Un objet peut être couvert par plusieurs downtimes. Shinken compte ceux qui
sont en cours (`scheduled_downtime_depth` dans Livestatus, `$HOSTDOWNTIME$` et
`$SERVICEDOWNTIME$` dans les commandes). L'objet sort de maintenance quand le
compteur revient à 0. Les notifications de début et de fin ne partent qu'au
premier et au dernier.

## Maintenance automatique

### À heures fixes : `maintenance_period`

Pour une maintenance qui revient chaque semaine (sauvegarde du dimanche
soir…), plutôt qu'un downtime manuel, utilisez la directive
`maintenance_period` de l'hôte ou du service :

```
define timeperiod {
    timeperiod_name     sauvegarde-dimanche
    alias               Sauvegarde hebdomadaire
    sunday              22:00-24:00
}
```

puis `maintenance_period  sauvegarde-dimanche` dans l'hôte. Shinken pose un
downtime au début de la plage et le retire à la fin.

### Selon un outil externe : `maintenance_check_command`

Un **check de maintenance** demande régulièrement à un outil (déploiement,
orchestrateur, CMDB) si l'objet est en maintenance. Il s'ajoute au check
normal et ne change pas l'état de l'objet.

```
define command {
    command_name    check_deploiement
    command_line    /usr/local/lib/shinken/plugins-local/check_deploiement.sh $HOSTNAME$
}

define service {
    use                         generic-service
    host_name                   srv-web-01
    service_description         Site public
    check_command               check_http!/
    maintenance_checks_enabled  1
    maintenance_check_command   check_deploiement
    maintenance_check_period    24x7
    maintenance_check_interval  5
    maintenance_retry_interval  1
}
```

| Directive | Rôle |
|---|---|
| `maintenance_checks_enabled` | `1` pour activer (défaut : `0`). |
| `maintenance_check_command` | commande à lancer, exécutée par un poller comme un check normal. **Obligatoire** : sans elle, il n'y a pas de check de maintenance. |
| `maintenance_check_period` | période où la commande est lancée. Absente = toujours. |
| `maintenance_check_interval` | minutes entre deux vérifications ; 0 (défaut) = 5 minutes. |
| `maintenance_retry_interval` | minutes entre deux vérifications pendant la maintenance ; 0 (défaut) = `maintenance_check_interval`. |

L'arbiter écrit un avertissement si la commande est absente ou inconnue, ou si
l'intervalle manque. Les checks actifs de l'objet doivent rester activés
(`active_checks_enabled 1`).

Le code retour de la commande décide :

| Code retour | Effet |
|---|---|
| 0 | en production : le downtime automatique prend fin |
| 2 | en maintenance : un downtime est posé, puis prolongé |
| 1, 3, autre, ou programme impossible à lancer | erreur écrite dans le journal du scheduler, avec la sortie de la commande ; l'objet est considéré en production |
| délai dépassé | résultat ignoré : l'objet reste comme il était, mais la maintenance n'est pas prolongée |

La maintenance doit être **confirmée** : après trois intervalles sans nouveau
code 2 (commande plus lancée, poller arrêté, délai toujours dépassé), l'objet
revient en production et le journal du scheduler contient `back to production:
no maintenance check confirmed the maintenance`. Hors de
`maintenance_check_period`, Shinken attend le début de la prochaine plage.
Après un redémarrage du scheduler, la commande a de nouveau trois intervalles
pour répondre.

Pour abandonner le check de maintenance, mettez `maintenance_checks_enabled 0` :
le downtime automatique prend fin au rechargement de la configuration.

Un programme introuvable ou non exécutable ne met donc jamais l'objet en
maintenance. Mettez le script lui-même dans `command_line`, pas son
interpréteur.

> **Attention** — `python3 /chemin/script.py` rend le code 2 si le script
> n'existe pas : pour Shinken, c'est une maintenance, et plus aucune alerte ne
> part. Testez la commande dans le conteneur du poller avant de l'activer, et
> surveillez la ligne `SERVICE MAINTENANCE ALERT` (ou `HOST MAINTENANCE ALERT`)
> du journal du scheduler.

### Reconnaître un downtime automatique

L'auteur est `system` et le commentaire commence par `this downtime was
automatically scheduled`. Si vous le supprimez à la main pendant la
maintenance, il est recréé aussitôt.

## Conservation après redémarrage

Acquittements, downtimes (y compris ceux des contacts) et commentaires sont
enregistrés par le module de rétention du scheduler, et rechargés après un
redémarrage ou un rechargement de la configuration (voir
[rétention](25-retention.md)).
