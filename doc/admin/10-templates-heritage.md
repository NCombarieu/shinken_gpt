# Modèles et héritage

**Public :** administrateur de la supervision, niveau avancé.

Les modèles (*templates*) évitent de répéter les mêmes directives dans des
centaines d'objets. Tout type d'objet (hôte, service, contact…) peut servir
de modèle.

## Définir et utiliser un modèle

Un modèle est un objet avec un `name` et `register 0` (il n'est pas
instancié, il sert seulement de source) :

```
define host {
    name                    serveur-linux
    use                     generic-host
    check_command           check_tcp!22
    hostgroups              linux
    notification_period     workhours
    register                0
}

define host {
    use                     serveur-linux
    host_name               srv-app-01
    address                 192.0.2.11
}
```

`srv-app-01` hérite de toutes les directives de `serveur-linux`, qui hérite
lui-même de `generic-host`. Une directive écrite dans l'objet l'emporte
toujours sur celle du modèle.

> **Attention** — Seul un objet avec `register 0` est un modèle. Un hôte réel ne peut
> pas en servir, même s'il a aussi un `name`. L'hôte qui l'utilise est chargé sans ses
> directives, avec un simple avertissement (`use/inherit from an unknown template`) : sans
> autre modèle, il n'a plus de `check_command` et reste toujours UP.

## Héritage multiple

`use` accepte plusieurs modèles séparés par des virgules. **Le premier
cité est prioritaire** : pour une directive définie dans plusieurs modèles,
c'est la valeur du plus à gauche qui est retenue.

```
define service {
    use                     5min_long,generic-service
    host_name               srv-app-01
    service_description     Charge
    check_command           check_nrpe!check_load
}
```

Ici `max_check_attempts` vient de `5min_long` (6) et non de
`generic-service` (3).

> **Attention** — Un modèle compte avec tout ce dont il hérite lui-même.
> `5min_long` hérite de `generic-service`, qui règle déjà les contacts et la
> période de notification. Avec `use 5min_long,service-bdd`, les
> `contact_groups` de `service-bdd` sont donc ignorés. Écrivez
> `use service-bdd,5min_long`, ou ne mettez pas de `use` dans les petits
> modèles.

Bonne pratique : des petits modèles spécialisés sans `use` (fréquence,
période, groupe de contacts), cités **avant** un modèle de base, plutôt qu'une
hiérarchie profonde difficile à lire.

## Héritage additif (`+`)

Par défaut, une directive de type liste écrite dans l'objet **remplace**
celle du modèle. Préfixée par `+`, elle **s'ajoute** à la valeur héritée :

```
define contactgroup {
    contactgroup_name       dba
    alias                   Équipe bases de données
}

define host {
    name                    serveur-critique
    contact_groups          admins
    register                0
}

define host {
    use                     serveur-critique,generic-host
    host_name               srv-bdd-01
    address                 192.0.2.30
    contact_groups          +dba
}
```

`srv-bdd-01` a pour groupes de contacts `admins,dba`. Le modèle peut aussi
utiliser `+` : la valeur s'ajoute alors à celle du modèle suivant.

`+` ne vaut que pour les directives de type liste. Dans une directive simple ou
une macro personnalisée (`_TELEPHONE  +33100000000`), c'est un caractère comme
un autre.

## Annuler une valeur héritée (`null`)

La valeur spéciale `null` efface une directive héritée qui contient un nom ou
une liste :

```
    event_handler           null
    contact_groups          null
```

- Un nom reprend sa valeur par défaut, une liste devient vide.
- `null` ne s'applique ni à un nombre, ni à un oui/non : `notification_interval
  null` est une erreur de configuration. Écrivez la valeur voulue.
- `contact_groups null` seul ne suffit pas à rendre un service muet : il prend
  alors les contacts de son hôte (voir ci-dessous). Ajoutez `contacts null`,
  ou plus simplement `notifications_enabled 0`.

## Héritage implicite hôte → service

Quelques directives d'un service non renseignées sont reprises de son hôte :
`contacts`, `contact_groups`, `notification_interval`,
`notification_period`, `resultmodulations`, `business_impact_modulations`,
`escalations`, `poller_tag`, `reactionner_tag`, `check_period`,
`business_impact`, `maintenance_period`, `priority`.

Cet héritage ne joue que si le service n'a **aucune** valeur, ni la sienne ni
celle d'un modèle. `generic-service` règle `contact_groups`,
`notification_interval`, `notification_period` et `check_period` : un service
qui l'utilise ne prend donc jamais ceux de l'hôte. Pour confier tous les
services d'un hôte à une autre équipe, écrivez votre propre modèle de service,
sans `contact_groups`.

## Appliquer un service à plusieurs hôtes

Un même service peut être défini une seule fois pour plusieurs hôtes :

```
define service {
    use                     generic-service
    hostgroup_name          linux
    service_description     SSH
    check_command           check_ssh
}
```

Tous les hôtes du groupe `linux` reçoivent ce service. On peut aussi :

- lister des hôtes : `host_name  srv-a,srv-b` ;
- exclure un hôte du groupe : `hostgroup_name  linux` **et**
  `host_name  !srv-test` dans le même service ;
- combiner des groupes : `hostgroup_name  linux&prod` (intersection),
  `linux|windows` (union), `linux&!test` (différence).

Voir [groupes](12-groupes.md).

> **Attention** — Un service n'hérite pas de `host_name` ni de `hostgroup_name` :
> écrivez-les dans chaque service, pas dans son modèle. Sinon Shinken refuse la
> configuration : `a service has been defined without host_name nor hostgroups`.

## Services attachés à un modèle d'hôte

Un service peut être rattaché à un **modèle** d'hôte : tous les hôtes qui
utilisent ce modèle le reçoivent.

```
define service {
    use                     generic-service
    host_name               serveur-linux
    service_description     Disque racine
    check_command           check_nrpe!check_disk_root
    register                0
}
```

Le `register 0` est obligatoire ici ; sans lui, Shinken chercherait un hôte
réel nommé `serveur-linux`.

Dans l'hôte, trois directives adaptent les services reçus d'un groupe ou d'un
modèle :

| Directive de l'hôte | Effet |
|---|---|
| `service_excludes  Disque racine,Swap` | l'hôte ne reçoit pas ces services |
| `service_includes  Disque racine` | l'hôte ne reçoit **que** ces services |
| `service_overrides  Disque racine,max_check_attempts 7` | change une directive d'un service pour cet hôte : `<service>,<directive> <valeur>`. À répéter, une ligne par changement |

N'écrivez pas les deux premières dans le même hôte : `service_excludes` l'emporte sur un
service qui vient d'un modèle, et `service_includes` sur les autres.
Elles valent aussi pour les services écrits directement pour cet hôte.
Elles prennent une liste séparée par des virgules, et trois formes de nom :

| Forme | Services visés |
|---|---|
| `Disque racine` | ce nom exact |
| `r:Disque` | expression régulière, comparée au **début** du nom : ici tous ceux qui commencent par « Disque ». Pas de virgule dans l'expression |
| `*` | tous |

`service_overrides` accepte les mêmes formes, un seul nom par ligne.

```
define host {
    use                     serveur-linux
    host_name               srv-ancien-01
    alias                   Ancien serveur : disques et charge seulement
    address                 192.0.2.41
    service_includes        r:Disque,Charge
}
```

Un nom qui ne correspond à rien ne donne pas d'avertissement avec `service_excludes` et
`service_includes`. Il en donne un avec `service_overrides`.

## Deux fois le même objet

Quand deux fichiers définissent le même hôte ou le même service, la dernière
définition lue est gardée, avec un avertissement (`duplicate host name …`). Les
dossiers sont lus dans l'ordre des lignes `cfg_dir` de `shinken.cfg` ; dans chacun,
fichiers et sous-dossiers sont lus par ordre alphabétique, les fichiers d'abord. Pour
choisir vous-même, ajoutez `definition_order` aux deux objets : la plus **petite**
valeur gagne (100 par défaut).

Pour refuser plutôt ces doublons, mettez `conflict_policy=strict` dans
`shinken.cfg` (`loose` par défaut).

## Vérifier le résultat

`shinken-arbiter -v` (ou `podman-compose run --rm --no-deps arbiter check`)
refuse une boucle entre modèles. Un modèle introuvable ne donne qu'un
`WARNING` :

```
WARNING: [Shinken] [items] Host 'srv-app-01' use/inherit from an unknown template ('serveur-linus') ! …
```

L'hôte est chargé **sans** les directives de ce modèle : lisez les
avertissements après chaque changement. Une directive inconnue est aussi
signalée ainsi (`Guessing the property … type because it is not in Host object
properties`) : c'est presque toujours une faute de frappe.

Pour voir les valeurs finales d'un objet, consultez sa page de
détail dans Thruk ou interrogez Livestatus
(`GET services` avec `Columns:`, voir [Livestatus](26-livestatus.md)).
