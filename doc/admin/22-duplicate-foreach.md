# Générer des services par hôte : `duplicate_foreach`

**Public :** administrateur de la supervision, niveau expert. Fonction
propre à Shinken.

Problème : chaque serveur a des disques, des interfaces ou des instances
différents. Plutôt qu'un service écrit à la main par disque et par serveur,
on décrit la liste **sur l'hôte**, et **un seul** service générique est
dupliqué pour chaque élément.

## Exemple : un service par système de fichiers

Sur l'hôte, une macro personnalisée liste les éléments et, pour chacun, ses
valeurs entre `$(` et `)$` :

```
define host {
    use             serveur-linux
    host_name       srv-bdd-01
    address         192.0.2.30
    _DISQUES        racine$(/)$, donnees$(/srv/data)$, journaux$(/var/log)$
}
```

Sur le service (souvent attaché à un modèle d'hôte ou à un groupe) :

```
define service {
    use                     generic-service
    hostgroup_name          linux
    service_description     Disque $KEY$
    duplicate_foreach       _DISQUES
    check_command           check_nrpe_args!check_disk!15%!10%!$VALUE$
}
```

Shinken crée sur `srv-bdd-01` trois services : `Disque racine`,
`Disque donnees` et `Disque journaux`, chacun avec son point de montage.
Un hôte du groupe sans macro `_DISQUES` ne reçoit aucun de ces services.

## Syntaxe

| Élément | Signification |
|---|---|
| `duplicate_foreach _NOM` | nom de la macro personnalisée de l'**hôte** qui porte la liste |
| `cle$(valeur)$` | un élément ; les éléments sont séparés par des virgules, et un élément vide est ignoré |
| `cle$(v1)$$(v2)$` | plusieurs valeurs pour un élément : `$VALUE1$`, `$VALUE2$`… |
| `cle` seule | élément sans valeur : utilise `default_value` du service. Sans elle, la valeur est vide, avec un avertissement si le service l'utilise |
| `$KEY$` | la clé ; utilisable dans `service_description`, `display_name`, `check_command`, `event_handler`, `service_dependencies` |
| `$VALUE$` | la (première) valeur, aux mêmes endroits sauf `service_description` |
| `_!NOM` (sur l'hôte) | clés à retirer de la liste `_NOM`, séparées par des virgules : utile quand la liste vient d'un modèle |

Dans `service_description`, les caractères interdits de la clé (parenthèses,
virgules, `$`…) sont remplacés par `_`.

### Plages de clés

| Clé | Clés créées |
|---|---|
| `disque[1-4]` | `disque1` à `disque4` |
| `disque[01-10]` | `disque01` à `disque10` : le nombre de chiffres est gardé |
| `disque[1-3,7]` | `disque1`, `disque2`, `disque3`, `disque7` |
| `port[1-9/4]` | un sur quatre : `port1`, `port5`, `port9` |
| `Gi[1-2]/0/[1-24]` | toutes les combinaisons |

Une plage à l'envers (`[5-2]`) est une erreur de configuration.

## Seuils par élément

Avec plusieurs valeurs, chaque élément porte ses propres seuils :

```
    _DISQUES        racine$(/)$$(20%)$$(10%)$, donnees$(/srv/data)$$(10%)$$(5%)$
```

```
    check_command   check_nrpe_args!check_disk!$VALUE2$!$VALUE3$!$VALUE1$
```

## Vérifier

`shinken-arbiter -v` refuse une plage invalide. Le nombre de services créés
apparaît dans la ligne `Checked N services`.

Trois fautes ne donnent qu'un `WARNING`, sur l'hôte. Les services sont quand
même créés, avec un nom étrange, un argument vide, ou sans une partie de la
liste :

| Avertissement | Cause |
|---|---|
| `'donnees$(/srv/data' in _DISQUES is not well written` | valeur mal fermée, ou virgule oubliée entre deux éléments |
| `the service … uses $VALUE$, but these keys of _DISQUES do not give it: …` | élément sans valeur, et service sans `default_value` |
| `the '+' of _DISQUES is a part of its first key` | `+` ne s'ajoute pas à la liste du modèle : une macro personnalisée la remplace toujours. Écrire la liste entière |

Pour voir les services créés après le rechargement :

```bash
printf 'GET services\nColumns: description check_command\nFilter: host_name = srv-bdd-01\n\n' | nc -N 127.0.0.1 50000
```
