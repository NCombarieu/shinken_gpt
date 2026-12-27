# Découverte automatique

**Public :** administrateur de la supervision, niveau expert.

`shinken-discovery` transforme ce qu'un scan a trouvé en fichiers de
configuration : un dossier par hôte, avec un fichier pour l'hôte et un par
service. Il ne modifie jamais la supervision en cours : **vous** relisez les
fichiers, puis vous les copiez dans `etc/hosts/`.

> **Ce qui est testé.** Le moteur, les règles et le script `nmap` le sont, avec
> un faux scan. Les scripts VMware, SAN, partages Windows et cluster, et l'option
> `--db` avec un vrai serveur MongoDB, ne le sont pas.

Un scan ne connaît ni le rôle ni l'importance d'une machine. Si vous avez un
inventaire (CMDB, IPAM, fichier tenu par l'équipe), générez plutôt les fichiers
depuis cet inventaire avec un petit script, et gardez la découverte pour trouver
ce que l'inventaire a oublié.

## Comment ça marche

1. Des **scripts** (`discoveryrun`) écrivent ce qu'ils trouvent, une donnée par
   ligne : `srv-web-01::openports=22,443`.
2. Des **règles** (`discoveryrule`) comparent ces données et ajoutent des
   propriétés à l'hôte, ou créent des services.
3. Les scripts de **second niveau** sont lancés pour chaque hôte qui passe leur
   filtre, puis les règles sont relues.
4. Les fichiers sont écrits dans le dossier que vous donnez.

| Fichier | Rôle |
|---|---|
| `etc/discovery/discovery.cfg` | configuration de l'outil : journal, fichiers lus, délai des scripts |
| `etc/discovery/discovery_runs.cfg` | scripts à lancer |
| `etc/discovery/discovery_rules.cfg` | règles |
| `etc/resource.d/nmap.cfg` | réseaux à scanner et vitesse du scan, si Shinken lance `nmap` lui-même |

L'arbiter ne lit pas `etc/discovery/` : une erreur dans ces fichiers n'arrête pas
la supervision.

## Exemple complet avec nmap

`nmap` a besoin des droits root et n'est pas dans l'image conteneur. Le plus
simple est de le lancer vous-même, puis de donner son résultat à l'outil. Ne
scannez que des réseaux pour lesquels vous avez une autorisation.

**1. Le script.** Ajoutez à la fin de `etc/discovery/discovery_runs.cfg` :

```
define command {
    command_name    nmap_fichier
    command_line    $PLUGINSDIR$/discovery/nmap_discovery_runner.py -s /etc/shinken/discovery/scan.xml
}

define discoveryrun {
    discoveryrun_name       nmap-fichier
    discoveryrun_command    nmap_fichier
}
```

**2. Les règles.** Ajoutez à la fin de `etc/discovery/discovery_rules.cfg` :

```
# Le port 22 est ouvert : ajouter l'hôte au groupe linux
define discoveryrule {
    discoveryrule_name      ssh
    creation_type           host
    openports               ^22$
    +hostgroups             linux
}

# Le port 443 est ouvert : créer un service
define discoveryrule {
    discoveryrule_name      https
    creation_type           service
    openports               ^443$
    use                     generic-service
    service_description     HTTPS
    check_command           check_https!/
}
```

Les groupes, modèles et commandes que vous nommez doivent exister dans votre
configuration.

**3. Le scan**, depuis le dossier de Shinken :

```bash
sudo nmap -sS -O -oX etc/discovery/scan.xml 192.0.2.0/24
```

**4. Les fichiers.** Avec `podman-compose` :

```bash
podman-compose exec arbiter sh -c \
    'mkdir -p /tmp/decouverte && shinken-discovery -o /tmp/decouverte -r nmap-fichier'
mkdir decouverte
podman-compose exec -T arbiter tar -C /tmp/decouverte -cf - . | tar -C decouverte -xf -
```

Avec les paquets :

```bash
mkdir decouverte
shinken-discovery -o decouverte -r nmap-fichier
```

L'hôte `srv-web-01` donne `decouverte/srv-web-01/srv-web-01.cfg` :

```
define host {
  host_name   srv-web-01
  address   192.0.2.11
  use   generic-host
  hostgroups   linux
}
```

et `decouverte/srv-web-01/HTTPS.cfg`, avec le service.

**5. Relire, copier dans `etc/hosts/`, vérifier, recharger** (voir
[démarrage rapide](01-demarrage-rapide.md)).

Le nom de domaine est retiré : `srv-web-01.example.com` donne `srv-web-01`. Si deux
machines ont le même nom court, mettez `strip_idname_fqdn=0` dans `discovery.cfg`.

## Options

| Option | Rôle |
|---|---|
| `-c fichier` | configuration à lire ; `/etc/shinken/discovery/discovery.cfg` par défaut |
| `-o dossier` | où écrire. Le dossier doit exister, sinon la commande s'arrête avec le code 2 |
| `-r script1,script2` | scripts de premier niveau à lancer ; tous par défaut. Les scripts de second niveau ne sont **pas** limités |
| `-w` | écraser les fichiers qui existent. Sans elle, ils sont gardés et seuls les nouveaux sont écrits |
| `--merge` | réunir en un seul hôte plusieurs adresses d'un même équipement, quand un script de second niveau donne le même nom |
| `-m NOM=valeur` | valeur d'une macro globale, par exemple `NMAPTARGETS=192.0.2.0/24`. À mettre en dernier |
| `--db module` | écrire aussi les hôtes (pas les services) dans MongoDB, collection `discovered_hosts`. `module` est un `define module` de `etc/modules/`, avec `uri` et `database`. Demande le paquet Python `pymongo` |
| `--backend module` | confier l'écriture à un module Python que vous fournissez. `--modules_path dossier` dit où le chercher ; par défaut, `modules_dir` de `shinken.cfg` |

L'outil affiche tout ce qu'il fait. En cas de surprise, cherchez dans cette
sortie `Got Raw disco data` (ce que les scripts ont trouvé) puis
`Generating a new rule` ou `Generating` (les règles retenues).

## Écrire une règle

| Ligne | Sens |
|---|---|
| `creation_type host` | la règle complète l'hôte ; `service` (par défaut) crée un service |
| `discoveryrule_order 10` | les règles d'hôte s'appliquent de la plus petite valeur à la plus grande (0 par défaut) |
| `openports ^22$` | filtre : expression régulière sur une donnée découverte. Plusieurs filtres doivent **tous** correspondre |
| `ostype linux,windows` | l'une des expressions suffit |
| `!fqdn ^test-` | la règle ne s'applique pas si cette donnée correspond |
| `use web` | écrit `use web`, et remplace ce que les règles précédentes ont mis |
| `+use web` | ajoute `web` à la liste |
| `-use web` | retire `web` de la liste |
| `_MACRO valeur` | ajoute une macro personnalisée |

Un nom que Shinken connaît comme propriété d'hôte ou de service (`use`,
`check_command`, `hostgroups`…) est écrit dans le résultat. Tout autre nom est un
filtre.

Le script `nmap` donne `isup`, `os`, `osversion`, `ostype`, `osvendor`,
`macvendor`, `openports`, `fqdn`, `ip`, et `parents` si le scan a l'option
`--traceroute`. Deux données sont écrites dans les fichiers : `ip`, qui devient
`address`, et `parents`, les routeurs qui mènent à l'hôte (voir
[parents](13-dependances-escalades.md#parents-topologie-réseau)). Les autres ne servent qu'aux filtres.

`parents` ne contient que des hôtes trouvés par la même découverte. Si vous ne copiez
pas le routeur dans `etc/hosts/`, retirez cette ligne : l'arbiter charge l'hôte sans le
parent inconnu, avec un avertissement à chaque fois. Une règle `parents` écrit autre chose à la place.

La règle fournie `HostGeneric` a l'ordre 999 pour que `generic-host` soit le
**dernier** modèle.

## Script de second niveau

Un `discoveryrun` avec au moins un filtre est lancé une fois par hôte qui
correspond, avec les données de l'hôte en macros : `openports` devient
`$_HOSTOPENPORTS$`.

```
define command {
    command_name    lire_version
    command_line    $LOCALPLUGINSDIR$/lire_version.sh "$HOSTNAME$" "$_HOSTIP$"
}

define discoveryrun {
    discoveryrun_name       version
    discoveryrun_command    lire_version
    openports               ^22$
}
```

Le script écrit ses lignes avec le **même** nom d'hôte :

```bash
#!/bin/sh
echo "$1::distribution=debian 13"
```

Une ligne `nom::_CLE=valeur` va directement dans l'hôte, comme macro
personnalisée.

> **Attention** — Les noms DNS, bannières et partages viennent du réseau, donc
> parfois d'un attaquant. L'outil en retire les caractères dangereux pour le
> shell, les fichiers et la configuration, mais **pas les espaces** : mettez
> toujours les macros entre guillemets dans la commande.

## Laisser Shinken lancer nmap

Le script fourni `nmap` lance `sudo nmap` lui-même. Il faut `nmap` et `sudo` sur
la machine, et le droit d'utiliser `sudo nmap` **sans mot de passe** pour le
compte qui lance la découverte. L'image conteneur ne le permet pas.

Mettez vos réseaux dans `etc/resource.d/nmap.cfg`, puis lancez
`shinken-discovery -o decouverte -r nmap`. Chaque script a une heure au plus
(`runners_timeout` dans `discovery.cfg`).

Sans `-r`, tous les scripts de premier niveau partent, dont `vsphere`, qui échoue
si vous n'avez pas défini `$VCENTER$`, `$VCENTERLOGIN$` et `$VCENTERPASSWORD$`.
