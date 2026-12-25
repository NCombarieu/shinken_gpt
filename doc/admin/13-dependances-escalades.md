# Dépendances et escalades

**Public :** administrateur de la supervision, niveau avancé.

## Pourquoi des dépendances

Quand le routeur d'un site tombe, tous les serveurs derrière lui deviennent
injoignables. Sans dépendances, vous recevez une alerte par serveur et par
service. Avec des dépendances, Shinken comprend que la **cause** est le
routeur et que le reste n'est qu'un **impact** : une seule alerte utile.

## Parents (topologie réseau)

```
define host {
    use             generic-host
    host_name       rt-site-b
    address         192.0.2.1
}

define host {
    use             generic-host
    host_name       srv-site-b-01
    address         192.0.2.40
    parents         rt-site-b
}
```

Si `srv-site-b-01` ne répond plus **et** que tous ses parents sont DOWN, il
passe en **UNREACHABLE** au lieu de DOWN. Les contacts ne reçoivent une
notification UNREACHABLE que si `u` figure dans `notification_options` de
l'hôte. C'est le cas dans `generic-host` : retirez `u` pour ne recevoir que
l'alerte du routeur. Si l'hôte est toujours en panne quand le routeur revient,
il passe DOWN et la notification part.

Avec `enable_problem_impacts_states_change=1` (`shinken.cfg`, activé dans la
configuration fournie), les éléments impactés changent immédiatement d'état
(hôtes en UNREACHABLE, services en UNKNOWN) sans attendre leur propre check.
Ajoutez `enable_problem_impacts_states_reprocessing=1` pour que ces liens entre
problème et impacts soient aussi retrouvés après un redémarrage ou un
rechargement (désactivé par défaut).

## Dépendance de service simple

Dans le service dépendant :

```
define service {
    use                     generic-service
    host_name               srv-app-01
    service_description     Application
    check_command           check_http!/sante
    service_dependencies    srv-bdd-01,MySQL
}
```

Tant que `MySQL` sur `srv-bdd-01` est WARNING, CRITICAL ou UNKNOWN,
`Application` ne notifie pas. Ses checks continuent. La liste est faite de
paires `hôte,service` : `srv-bdd-01,MySQL,srv-cache-01,Redis`. Pour dépendre
d'un service du même hôte, laissez le nom d'hôte vide : `,MySQL`.

Quand `Application` échoue, Shinken relance d'abord le check de `MySQL`, pour
savoir lequel des deux est la cause.

Un service dépend aussi de **son hôte** : il n'est pas notifié tant que
l'hôte est DOWN.

Une dépendance retarde la notification, elle ne la supprime pas. Un service qui
tombe en panne **pendant** celle de son hôte ou du service dont il dépend, et
qui ne revient pas avec lui, est notifié au premier résultat de check reçu après
ce retour. Exemple : un serveur redémarre, mais son service web ne se relance
pas. Les rappels d'un service déjà en panne s'arrêtent aussi pendant la panne du
maître. Voir
[quand une notification est bloquée](17-notifications.md#quand-une-notification-est-bloquée).

## Objets de dépendance

Pour un contrôle fin (états concernés, période), utilisez les objets
`servicedependency` et `hostdependency` (exemples commentés dans
`etc/dependencies/sample.cfg`) :

```
define servicedependency {
    host_name                       srv-bdd-01
    service_description             MySQL
    dependent_host_name             srv-app-01
    dependent_service_description   Application
    execution_failure_criteria      c,u
    notification_failure_criteria   c,u
    dependency_period               24x7
}
```

| Directive | Effet quand le maître est dans l'un des états listés |
|---|---|
| `execution_failure_criteria` | les checks du dépendant sont suspendus |
| `notification_failure_criteria` | les notifications de problème du dépendant sont suspendues |

États : `o` OK/UP, `w` WARNING, `c` CRITICAL, `u` UNKNOWN (service) ou
UNREACHABLE (hôte), `d` DOWN, `p` PENDING, `n` aucun (valeur par défaut des
deux directives : sans elles, l'objet n'a aucun effet).

Les hôtes se donnent aussi par groupe : `hostgroup_name` pour le maître,
`dependent_hostgroup_name` pour le dépendant. Chaque dépendant dépend de
**tous** les maîtres. Dans un `servicedependency` sans hôte ni groupe
dépendant, les hôtes dépendants sont ceux du maître. Pour lier alors les
services hôte par hôte, ajoutez `explode_hostgroup 1` à un `hostgroup_name`.

## Escalades

Une escalade change les destinataires quand un problème dure : par exemple
l'astreinte, puis le responsable.

> **Attention** — Tant qu'une escalade s'applique, ses contacts **remplacent**
> ceux de l'objet. Pour garder l'équipe habituelle dans la boucle, ajoutez-la
> à l'escalade : `contact_groups  admins,astreinte`.

Le groupe `astreinte` doit exister, sinon la configuration est refusée. Il est commenté
dans `etc/contactgroups/exemples.cfg` : activez-le et donnez-lui de vrais contacts.

Avec `notification_interval 0` sur l'hôte ou le service, une seule
notification part et **aucune escalade ne se déclenche**.

Les exemples utilisent un groupe de contacts `astreinte`, absent de la configuration
livrée. Créez-le, puis donnez-le aux personnes concernées avec `contactgroups` :

```
define contactgroup {
    contactgroup_name       astreinte
    alias                   Équipe d'astreinte
}
```

### Forme Nagios : par numéro de notification

```
define serviceescalation {
    host_name               srv-web-01
    service_description     HTTPS
    contact_groups          admins,astreinte
    first_notification      3
    last_notification       5
    notification_interval   30
    escalation_period       24x7
    escalation_options      w,u,c,r
}
```

De la 3e à la 5e notification, les messages vont aux groupes `admins` et
`astreinte`, et les rappels passent à 30 minutes. `last_notification 0` = sans
fin. `hostescalation` fonctionne de même pour les hôtes.

Le délai avant l'escalade dépend du service : avec le `notification_interval`
de `generic-service` (1440 minutes), la 3e notification part au bout de
**deux jours**. La forme suivante évite ce calcul.

### Forme Shinken : par durée, réutilisable

```
define escalation {
    escalation_name             vers-astreinte-1h
    first_notification_time     60
    last_notification_time      0
    notification_interval       30
    contact_groups              admins,astreinte
}
```

Puis, dans un hôte, un service ou un modèle : `escalations
vers-astreinte-1h`. L'escalade s'applique 60 minutes après le début du
problème (passage en HARD), quel que soit le nombre de notifications déjà
envoyées : la règle reste vraie même si vous changez `notification_interval`,
et la notification part à ce moment, sans attendre le prochain rappel.

| Directive | Rôle |
|---|---|
| `first_notification_time`, `last_notification_time` | début et fin, en minutes depuis le début du problème ; `0` = sans fin. Les deux sont obligatoires |
| `notification_interval` | rappels pendant l'escalade ; n'est pris que s'il est plus court que celui de l'objet |
| `escalation_period` | période où l'escalade s'applique (toujours par défaut) |
| `escalation_options` | états concernés : `d,u,r,w,c` par défaut |

Le retour à la normale est annoncé à tous ceux qui ont reçu une notification
du problème, escalade comprise.

## Vérifier

`shinken-arbiter -v` refuse les boucles de dépendance et les dépendances ou
escalades inconnues. Un parent inconnu ne donne qu'un `WARNING` (`the parent
'rt-site-c' on host 'srv-site-b-01' is unknown!`) : l'hôte est chargé sans lui.
Dans Thruk, la page d'un hôte affiche ses parents et les éléments impactés.
