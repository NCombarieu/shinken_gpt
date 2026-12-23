# Business rules : superviser un service métier

**Public :** administrateur de la supervision, niveau expert. Fonction
propre à Shinken (absente de Nagios).

Une *business rule* calcule l'état d'un service à partir de l'état d'autres
hôtes et services, avec des opérateurs logiques. Elle répond à la question
métier : « le site de commande en ligne fonctionne-t-il ? » plutôt que « le
serveur web n° 2 est-il en panne ? ».

## Exemple

Le site fonctionne si au moins un des deux frontaux web répond **et** que la
base de données répond :

```
define host {
    use                 generic-host
    host_name           metier
    alias               Services métier
    address             127.0.0.1
    check_command       check_dummy!0!Hôte logique des services métier
}

define service {
    use                     generic-service
    host_name               metier
    service_description     Commande en ligne
    check_command           bp_rule!(srv-web-01,HTTPS | srv-web-02,HTTPS) & srv-bdd-01,MySQL
    check_interval          1
    max_check_attempts      1
    business_impact         5
    business_rule_output_template   $STATUS$ $([$STATUS$: $HOSTNAME$,$SERVICEDESC$] )$
}
```

`bp_rule` est une commande interne : rien n'est exécuté par un poller,
l'état est calculé par le scheduler à partir de l'état **HARD** des
éléments (un élément en état SOFT n'est pas encore pris en compte, un élément
jamais vérifié compte comme OK).

La règle est recalculée à chaque check du service métier, pas quand un élément
change. D'où `check_interval 1` : avec les 5 minutes et les 3 tentatives de
`generic-service`, l'alerte métier partirait jusqu'à 9 minutes après celle de
l'élément. `max_check_attempts 1` ne fait pas de fausse alerte, car la panne des
éléments est déjà confirmée.

## Syntaxe

| Élément | Signification |
|---|---|
| `hôte,service` | l'état d'un service |
| `hôte` | l'état d'un hôte (UP = OK, DOWN = CRITICAL) |
| `A & B` | ET : l'état le **plus grave** des deux |
| `A \| B` | OU : l'état le **moins grave** des deux |
| `!A` | NON : inverse OK et CRITICAL (WARNING et UNKNOWN ne changent pas). `!srv-b` est OK quand `srv-b` est DOWN, CRITICAL quand il est UP |
| `( … )` | regroupement |
| `,service` | un service du même hôte que la règle |
| `N of: A & B & C` | OK si au moins N éléments sont OK, sinon l'état le plus grave (ex. `2 of: srv-a,HTTP & srv-b,HTTP & srv-c,HTTP`) |
| `N% of: …` | idem en pourcentage |
| `-N of: …` | OK si tous les éléments sauf N, au plus, sont OK |
| `O,W,C of: …` | trois seuils : O éléments OK pour être OK, W éléments en problème pour passer WARNING, C éléments CRITICAL pour passer CRITICAL (ex. `3,1,2 of: …`) |

La forme à trois seuils regarde dans l'ordre : assez de CRITICAL, assez de
problèmes, assez de OK. Un élément UNKNOWN est un problème, mais il ne donne
jamais WARNING : s'il manque des OK et que W n'est atteint qu'avec des UNKNOWN,
la règle est UNKNOWN. Si aucun seuil n'est atteint, elle est OK.

La virgule sépare uniquement l'hôte du service : entre les éléments, il faut
`&` ou `|` (dans une règle `N of:`, les deux ont le même sens). Hors de `N of:`,
`&` et `|` ne se mélangent pas au même niveau : écrire `(A & B) | C`, et non
`A & B | C`.

Du moins grave au plus grave : OK, WARNING, UNKNOWN, CRITICAL. Une exception :
quand il ne reste que des éléments CRITICAL et UNKNOWN, `|` donne CRITICAL.

Une règle mal écrite, un hôte ou un service inconnu et un motif qui ne trouve
rien sont des erreurs de configuration : l'arbiter nomme le service en cause et
refuse de démarrer.

```
ERROR: [Shinken] Commande en ligne: my business rule is invalid
ERROR: [Shinken] Commande en ligne: Business rule 'a,x & b,x | b,y' mixes & and |, use parentheses
```

Tous les éléments d'une règle doivent être dans le même
[realm](20-architecture-distribuee.md#realms--supervision-multi-sites).

### Sélection d'éléments par groupe, motif ou étiquette

Un préfixe permet de viser un ensemble d'éléments :

| Préfixe | Exemple | Éléments |
|---|---|---|
| `g:` | `g:web,HTTPS` | le service HTTPS de tous les hôtes du groupe `web` |
| `r:` | `r:^srv-web-[0-9]+,HTTPS` | les hôtes dont le nom correspond à l'expression régulière |
| `l:` | `l:prod,HTTPS` | les hôtes portant l'étiquette `prod` (directive `labels`) |
| `t:` | `t:serveur-linux,HTTPS` | les hôtes qui héritent du modèle `serveur-linux` (les « tags » d'un objet sont ses modèles) |

À droite de la virgule, le nom du service peut être `*` (tous), `r:` (expression
régulière), `g:` (groupe de services) ou `l:` (étiquette du service) :
`srv-web-01,r:^HTTP`. L'étoile seule n'est pas acceptée à gauche pour un
service : écrivez `r:.*,HTTPS`.

Exemple : « au moins 2 frontaux sur l'ensemble du groupe `web` » :
`bp_rule!2 of: g:web,HTTPS`.

## Notifications des business rules

Le service métier notifie comme tout service. Directives utiles :

| Directive | Effet |
|---|---|
| `business_rule_smart_notifications 1` | pas de notification si tous les éléments en panne sont déjà acquittés |
| `business_rule_downtime_as_ack 1` | avec la directive précédente : un élément en downtime, ou dont l'hôte est en downtime, compte comme acquitté |
| `business_rule_output_template` | modèle du texte de sortie ; **sans lui, la sortie est vide**. La partie entre `$(` et `)$` est répétée pour chaque élément en problème. Le modèle de l'exemple donne `CRITICAL [CRITICAL: srv-bdd-01,MySQL]` |

Contactez l'équipe métier sur le service métier, et l'équipe technique sur
les éléments : chacun reçoit l'alerte qui le concerne.

## Impacts et causes

Avec une business rule, Shinken relie les problèmes techniques (causes) aux
services métier touchés (impacts). Dans Thruk, la page d'un service métier
montre les éléments qui le composent. Le `business_impact` (0 à 5) des
services métier permet aussi de trier les problèmes par importance, et de
filtrer les notifications (`min_business_impact` des contacts).
