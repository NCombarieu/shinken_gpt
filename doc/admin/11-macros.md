# Macros

**Public :** administrateur de la supervision, niveau avancé.

Une macro est un nom entre `$…$` remplacé par sa valeur au moment
d'exécuter une commande. C'est ce qui permet d'écrire **une** commande de
check pour **tous** les hôtes.

```
define command {
    command_name    check_tcp
    command_line    $NAGIOSPLUGINSDIR$/check_tcp -H $HOSTADDRESS$ -p $ARG1$
}
```

Pour l'hôte `srv-web-01` (adresse `192.0.2.10`) et `check_command
check_tcp!443`, Shinken exécute
`/usr/lib/nagios/plugins/check_tcp -H 192.0.2.10 -p 443`.

## Les arguments `$ARGn$`

Dans `check_command`, tout ce qui suit le nom de la commande est découpé sur
`!` : `$ARG1$` est le premier morceau, `$ARG2$` le deuxième, etc.

```
check_command    check_local_disk!20%!10%!/var
#                                 ARG1 ARG2 ARG3
```

Pour mettre un `!` littéral dans un argument, écrivez `\!`. Pour un `;`,
écrivez `\;` : un `;` seul commence un commentaire, dans tous les fichiers de
configuration.

## Macros standard

Les plus utilisées :

| Macro | Valeur |
|---|---|
| `$HOSTNAME$`, `$HOSTALIAS$`, `$HOSTADDRESS$` | nom, alias, adresse de l'hôte |
| `$HOSTSTATE$`, `$HOSTOUTPUT$` | état et sortie du dernier check de l'hôte |
| `$SERVICEDESC$`, `$SERVICESTATE$`, `$SERVICEOUTPUT$` | nom, état, sortie du service |
| `$SERVICESTATETYPE$`, `$SERVICEATTEMPT$` | SOFT/HARD et numéro de tentative (utiles dans un event handler) |
| `$SERVICEPERFDATA$`, `$HOSTPERFDATA$` | données de performance |
| `$CONTACTNAME$`, `$CONTACTEMAIL$`, `$CONTACTPAGER$` | contact notifié (commandes de notification) |
| `$NOTIFICATIONTYPE$` | PROBLEM, RECOVERY, ACKNOWLEDGEMENT, FLAPPINGSTART, DOWNTIMESTART… |
| `$LONGDATETIME$`, `$TIMET$` | date lisible, horodatage Unix |

Les dates sont au format `jj-mm-aaaa` (`$SHORTDATETIME$` : `23-12-2026
09:47:03`) et `$LONGDATETIME$` est en anglais (`Wed 23 Dec 09:47:03 UTC 2026`).
Les deux suivent le fuseau horaire du scheduler.

La liste exhaustive, générée depuis le code, est dans la
[référence des macros](reference/macros.md).

## Macros de ressource (`$USER1$`, `$NAGIOSPLUGINSDIR$`…)

Les macros définies dans `etc/resource.d/*.cfg` sont globales. Elles servent
pour les chemins et pour les **identifiants techniques**, qui n'apparaissent
ainsi ni dans les définitions d'hôtes ni dans les interfaces :

```
# etc/resource.d/databases.cfg
$MYSQLUSER$=supervision
$MYSQLPASSWORD$=un-mot-de-passe-long
```

Une valeur avec un `;` s'écrit `\;`. Le mot de passe se retrouve dans la ligne
de commande du plugin : il est lisible par qui peut lister les processus du
poller, et dans les journaux des daemons quand `log_level` vaut `DEBUG`.
Préférez un plugin qui lit un fichier de mot de passe quand il existe.

Macros de chemins fournies (`etc/resource.d/paths.cfg`). Les paquets deb et rpm
y mettent leurs propres dossiers :

| Macro | Dossier (dans les conteneurs) | Contenu |
|---|---|---|
| `$NAGIOSPLUGINSDIR$` et son alias historique `$USER1$` | `/usr/lib/nagios/plugins` | plugins standard (paquet `monitoring-plugins`, `check_nrpe`, scripts SNMP) |
| `$PLUGINSDIR$` | `/usr/local/lib/shinken/libexec` | scripts fournis par Shinken (notification par e-mail…) |
| `$LOCALPLUGINSDIR$` | `/usr/local/lib/shinken/plugins-local` | **vos** scripts, déposés dans `plugins-local/` (voir [écrire un plugin](16-ecrire-un-plugin.md)) |

Une configuration Nagios ou Shinken existante qui utilise `$USER1$`
fonctionne sans modification.

## Macros personnalisées (`_VARIABLE`)

Toute directive dont le nom commence par `_` dans un hôte, un service ou un
contact crée une **macro personnalisée** :

| Défini dans | Directive | Macro |
|---|---|---|
| un hôte | `_SNMPCOMMUNITY  monsecret` | `$_HOSTSNMPCOMMUNITY$` |
| un service | `_SEUIL_WARN  80` | `$_SERVICESEUIL_WARN$` |
| un contact | `_TELEPHONE  +33100000000` | `$_CONTACTTELEPHONE$` |

Les macros personnalisées s'héritent par les modèles, ce qui permet une
valeur par défaut redéfinie au cas par cas. C'est ce que fait la
configuration fournie pour la communauté SNMP :

```
# etc/templates/generic-host.cfg
    _SNMPCOMMUNITY      $SNMPCOMMUNITYREAD$      ; valeur par défaut (resource.d)

# un hôte particulier
    _SNMPCOMMUNITY      communaute-du-site-b

# la commande
    command_line   ... -C $_HOSTSNMPCOMMUNITY$
```

Les macros sont résolues récursivement : une macro personnalisée peut
contenir une macro de ressource, comme ci-dessus.

Usage typique : seuils propres à un hôte, sans multiplier les commandes :

```
define host {
    use             serveur-linux
    host_name       srv-bdd-01
    address         192.0.2.30
    _DISK_WARN      10%
    _DISK_CRIT      5%
}

define service {
    use                     generic-service
    hostgroup_name          linux
    service_description     Disque racine
    check_command           check_nrpe_args!check_disk!$_HOSTDISK_WARN$!$_HOSTDISK_CRIT$!/
}
```

## Macros « à la demande »

On peut lire la valeur d'un **autre** objet en ajoutant son nom :
`$HOSTSTATE:srv-bdd-01$`, `$SERVICESTATE:srv-bdd-01:MySQL$`. Les macros
personnalisées s'écrivent de même : `$_HOSTSITE:srv-bdd-01$`. Utile dans un
message de notification ou un event handler.

## Points d'attention

- Une macro inconnue (faute de frappe, macro personnalisée absente, hôte
  inconnu dans une macro à la demande) est
  remplacée par une **chaîne vide**, sans erreur : le plugin reçoit alors un
  argument manquant. Vérifiez la ligne finale dans Thruk (page du service,
  *Check Command*) ou en lançant la commande à la main (voir
  [écrire un plugin](16-ecrire-un-plugin.md)).
- `$$` produit un `$` littéral.
- `enable_environment_macros=0` dans le `shinken.cfg` fourni : les macros ne
  sont **pas** exportées en variables d'environnement (`NAGIOS_HOSTNAME`…) vers
  les plugins, notifications et event handlers. Si la ligne est absente, elles
  le sont, ce qui coûte du temps à chaque commande. Leur contenu est brut : le
  filtre décrit ci-dessous ne s'y applique pas.

## Sorties de plugins et sécurité

Une machine supervisée écrit ce qu'elle veut dans la sortie de ses plugins. Si
cette sortie arrive dans une commande (`$SERVICEOUTPUT$` dans une
notification), elle pourrait y faire exécuter un programme. Shinken la filtre
donc :

- les caractères listés dans `illegal_macro_output_chars` (`shinken.cfg`,
  `` `~\$&|'"<>; `` par défaut) sont **retirés** ;
- un retour à la ligne devient un espace, ou les deux caractères `\n` dans
  `$LONGSERVICEOUTPUT$` et `$LONGHOSTOUTPUT$` ;
- une macro écrite par un plugin n'est jamais remplacée par sa valeur ;
- dans les données de performance, les `;` et `~` des seuils sont conservés.

| Filtré | Pas filtré |
|---|---|
| `$HOSTOUTPUT$`, `$SERVICEOUTPUT$`, `$LONG…OUTPUT$`, `$…PERFDATA$` | noms, adresses, alias, macros de ressource : ils viennent de vos fichiers |
| auteurs et commentaires (`$NOTIFICATIONCOMMENT$`, `$SERVICEACKCOMMENT$`…) | macros personnalisées écrites dans vos fichiers |
| macros personnalisées changées par une commande externe (`CHANGE_CUSTOM_HOST_VAR`…) | |

Conséquence visible : un message de notification perd les guillemets, `$` ou
`<` de la sortie d'origine. L'interface web, elle, montre la sortie complète.

Dans `shinken.cfg`, le `;` s'écrit `\;` :

```
illegal_macro_output_chars=`~\$&|'"<>\;
```

Une valeur vide désactive tout le filtre (`shinken-arbiter -v` affiche un
avertissement) : ne le faites pas. Le filtre ne dispense pas de protéger vos
commandes : mettez les macros entre guillemets doubles (`"$SERVICEOUTPUT$"`),
une sortie contenant des espaces est sinon découpée en plusieurs arguments.
