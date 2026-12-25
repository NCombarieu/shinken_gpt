# Périodes de temps

**Public :** administrateur de la supervision, niveau avancé.

Une période (`define timeperiod`) décrit des plages horaires. Elle est
utilisée par `check_period`, `notification_period`, `maintenance_period`,
`escalation_period`, `dependency_period` et les périodes des contacts.

Les heures sont interprétées dans le **fuseau horaire des daemons** : la
variable `TZ` du déploiement (par défaut `Europe/Paris`, voir
[configuration du déploiement](../exploitation/02-configuration.md)).

## Syntaxe

```
define timeperiod {
    timeperiod_name     astreinte
    alias               Hors heures ouvrées
    monday              00:00-09:00,18:00-24:00
    tuesday             00:00-09:00,18:00-24:00
    wednesday           00:00-09:00,18:00-24:00
    thursday            00:00-09:00,18:00-24:00
    friday              00:00-09:00,18:00-24:00
    saturday            00:00-24:00
    sunday              00:00-24:00
}
```

Chaque ligne associe un **jour ou une date** à une ou plusieurs **plages**.

- Une plage s'écrit `HH:MM-HH:MM`, toujours avec deux chiffres : `09:00`, pas
  `9:00`. `24:00` désigne la fin de la journée.
- Plusieurs plages se séparent par des virgules, **sur la même ligne**. Si le
  même jour figure sur deux lignes, la dernière remplace la première.
- Les noms de jours et de mois s'écrivent en anglais et **en minuscules**.
- Un commentaire en fin de ligne commence par `;`, pas par `#`.

| Forme | Exemple | Signification |
|---|---|---|
| jour de la semaine | `monday 09:00-18:00` | chaque lundi |
| date fixe chaque année | `july 14 00:00-24:00` | chaque 14 juillet |
| date précise | `2027-03-29 00:00-24:00` | une seule fois |
| jour du mois | `day 1 00:00-06:00` | le 1er de chaque mois ; `day -1` = dernier jour |
| n-ième jour de la semaine du mois | `monday 1 september 00:00-24:00` | premier lundi de septembre ; `-1` = dernier |
| n-ième jour de la semaine, tous les mois | `sunday 2 00:00-04:00` | deuxième dimanche de chaque mois |
| intervalle de jours | `day 25 - 5 00:00-24:00` | du 25 au 5 du mois suivant |
| intervalle de dates | `december 24 - january 2 00:00-24:00` | du 24 décembre au 2 janvier |
| un jour sur N | `2027-01-04 / 14 00:00-24:00` | tous les 14 jours à partir du 4 janvier 2027 |
| un jour sur N dans un intervalle | `day 1 - 15 / 5 00:00-24:00` | le 1, le 6 et le 11 de chaque mois |

Dans un intervalle, laissez une espace **de chaque côté du tiret** : `day 1 - 5`
est accepté, `day 1-5` est ignoré.

> **Attention** — Une date précise (`2027-03-29`) ne vaut que pour cette
> année : mettez-la à jour chaque année (jours fériés mobiles).

## Heures de nuit

Une plage ne passe pas minuit. `22:00-06:00` fait **refuser la
configuration**. Écrivez deux plages : la fin du jour, puis le début du jour
suivant. La nuit du lundi au mardi s'écrit :

```
define timeperiod {
    timeperiod_name     nuit-du-lundi
    alias               Lundi 22 h à mardi 6 h
    monday              22:00-24:00
    tuesday             00:00-06:00
}
```

Pour toutes les nuits, chaque jour porte les deux morceaux
(`00:00-06:00,22:00-24:00`).

## Exclusions

`exclude` retire d'autres périodes. C'est la façon de gérer les jours fériés :

```
define timeperiod {
    timeperiod_name     astreinte-semaine
    alias               Lundi à vendredi, hors jours fériés
    monday              18:00-24:00
    tuesday             00:00-09:00,18:00-24:00
    wednesday           00:00-09:00,18:00-24:00
    thursday            00:00-09:00,18:00-24:00
    friday              00:00-09:00
    exclude             jours-feries-fr
}
```

`exclude` accepte plusieurs noms séparés par des virgules. L'exclusion gagne
toujours sur les plages de la période.

La période `jours-feries-fr` fournie (`etc/timeperiods/jours-feries-fr.cfg`)
contient les jours fériés français à date fixe. Ajoutez-y chaque année lundi
de Pâques, Ascension et lundi de Pentecôte sous forme de dates précises.

> **Attention** — Une période inconnue dans `exclude` ne bloque pas le
> démarrage. L'arbiter écrit un avertissement et les heures ne sont **pas**
> exclues : une faute de frappe rend les jours fériés notifiables.

## Héritage

Une période peut hériter d'une autre avec `use`, comme un hôte (voir
[modèles et héritage](10-templates-heritage.md)). La période héritée doit être un
modèle : `name` et `register 0`. Les jours absents viennent
du modèle ; un jour écrit dans la période remplace celui du modèle.
`exclude` est hérité : `exclude +autre` ajoute une période à celles du modèle,
`exclude null` les annule.

```
define timeperiod {
    name                semaine-usine
    monday              05:00-21:00
    tuesday             05:00-21:00
    wednesday           05:00-21:00
    thursday            05:00-21:00
    friday              05:00-21:00
    exclude             jours-feries-fr
    register            0
}

define timeperiod {
    timeperiod_name     production
    alias               Usine, samedi matin compris
    use                 semaine-usine
    saturday            05:00-12:00
}
```

## Périodes fournies

| Nom | Contenu |
|---|---|
| `24x7` | en permanence |
| `workhours` | du lundi au vendredi, 9 h - 18 h, hors jours fériés |
| `jours-feries-fr` | jours fériés français à date fixe (à exclure, pas à utiliser seule) |
| `none` | jamais (désactive une notification ou un check sans supprimer sa définition) |

## Changer de réglage selon l'heure (modulations)

Une modulation remplace un réglage pendant une période. Sans période, elle s'applique
toujours.

| Objet | Ce qu'il remplace | Sa période | Directive de l'hôte ou du service |
|---|---|---|---|
| [`macromodulation`](reference/objet-macromodulation.md) | la valeur d'une macro personnalisée, un seuil par exemple | `modulation_period` | `macromodulations` |
| [`checkmodulation`](reference/objet-checkmodulation.md) | la commande de check | `check_period` | `checkmodulations` |
| [`resultmodulation`](reference/objet-resultmodulation.md) | le code retour du plugin | `modulation_period` | `resultmodulations` |
| [`businessimpactmodulation`](reference/objet-businessimpactmodulation.md) | l'importance métier (`business_impact`), avec une minute de retard au plus | `modulation_period` | `business_impact_modulations` |

Exemple, avec la période `astreinte` du début de cette page. Hors des heures ouvrées, le
disque a des seuils plus souples et ne donne jamais CRITICAL, et seul le port du site de
paie est vérifié. Le jour, ce site a l'importance maximale :

```
define macromodulation {
    macromodulation_name    seuils-souples
    modulation_period       astreinte
    _DISK_WARN              5%
    _DISK_CRIT              2%
}

define resultmodulation {
    resultmodulation_name   critical-en-warning
    modulation_period       astreinte
    exit_codes_match        2
    exit_code_modulation    1
}

define checkmodulation {
    checkmodulation_name    port-seulement
    check_period            astreinte
    check_command           check_tcp!443
}

define businessimpactmodulation {
    business_impact_modulation_name   vital-le-jour
    modulation_period                 workhours
    business_impact                   5
}

define host {
    use                 generic-host
    host_name           srv-paie-01
    address             192.0.2.45
    _DISK_WARN          20%
    _DISK_CRIT          10%
    macromodulations    seuils-souples
}

define service {
    use                     generic-service
    host_name               srv-paie-01
    service_description     Disque racine
    check_command           check_nrpe_args!check_disk!$_HOSTDISK_WARN$!$_HOSTDISK_CRIT$!/
    resultmodulations       critical-en-warning
}

define service {
    use                             generic-service
    host_name                       srv-paie-01
    service_description             Paie
    check_command                   check_https!/paie
    checkmodulations                port-seulement
    business_impact_modulations     vital-le-jour
}
```

Chaque directive accepte plusieurs noms, séparés par des virgules. La première modulation
active est prise. `resultmodulations` fait exception : toutes celles qui sont actives
s'appliquent, l'une après l'autre. Un problème qui dure change alors de gravité au
passage de la période, et il est notifié de nouveau.

## Vérifier une période

La [vérification de la configuration](01-demarrage-rapide.md#5-vérifier-la-configuration)
distingue deux cas. Lisez aussi les avertissements : ils n'arrêtent rien.

| Message | Conséquence |
|---|---|
| `ERROR` `'22:00-06:00' ends before its start` | configuration refusée |
| `ERROR` `'9:00-18:00' is not a range of hours like 09:00-12:00` | configuration refusée |
| `WARNING` `invalid entry 'mondey 08:00-12:00'` | ligne **ignorée** : jour mal écrit, majuscule, tiret sans espaces |
| `WARNING` `'monday 08:00-12:00' is ignored, replaced by …` | jour écrit deux fois |
| `WARNING` `unknown timeperiod '…' in exclude` | exclusion ignorée |

Une période qui n'a plus aucune heure valide dans l'année qui vient (dates
passées, tout exclu) est acceptée. Dans ce cas, plus aucun check n'est
planifié avec elle, et plus aucun problème n'est notifié. Le scheduler l'écrit
dans son journal :

```
[service::srv-web-01/HTTP] no valid time within a year in the period 'fermeture-2025', no check is scheduled
```

Dans Thruk, la page *Configuration → Time Periods* affiche les périodes
chargées.
