# Recette : site web HTTP/HTTPS et certificat TLS

**Principe :** le poller interroge le site comme le ferait un navigateur,
avec `check_http` ou `check_curl` (monitoring-plugins).

## 1. Déclarer le site

Le plus simple est un hôte par site, dont l'adresse est le **nom DNS** : il
sert à la fois à la connexion et comme nom virtuel (en-tête `Host` et SNI
TLS), indispensable sur un serveur qui héberge plusieurs sites.

```
define host {
    use                 generic-host
    host_name           www.example.com
    address             www.example.com
    check_command       check_tcp!443
    hostgroups          web
}
```

`check_tcp!443` remplace le ping, souvent filtré devant un site web.

## 2. Commandes fournies

`etc/commands/check_http.cfg` :

| Commande | Vérifie |
|---|---|
| `check_http!<URL>` | la page répond en HTTP : OK pour un code 2xx ou 3xx, WARNING pour 4xx, CRITICAL pour 5xx |
| `check_https_verified!<URL>` | idem en HTTPS, avec SNI, et le certificat est valable pour ce site |
| `check_https_certificate_verified!<jours warn>,<jours crit>` | délai avant expiration du certificat, et certificat valable pour ce site |
| `check_https!<URL>`, `check_https_certificate!<jours warn>,<jours crit>` | idem, mais **n'importe quel certificat** est accepté (voir [ci-dessous](#3-vérifier-le-certificat)) |

```
define service {
    use                     generic-service
    hostgroup_name          web
    service_description     HTTPS
    check_command           check_https_verified!/
}

define service {
    use                     generic-service
    hostgroup_name          web
    service_description     Certificat TLS
    check_command           check_https_certificate_verified!30,14
    check_interval          1440
    retry_interval          60
}
```

Avec `30,14`, le service passe WARNING 30 jours avant l'expiration et
CRITICAL à 14 jours : de quoi renouveler sans urgence. Un check par jour
suffit.

## 3. Vérifier le certificat

Les commandes `_verified` vérifient l'autorité, le nom et les dates. Un certificat
refusé rend CRITICAL :
`cURL returned 60 - SSL certificate problem: self-signed certificate`.

> **Attention** — `check_https` et `check_https_certificate` acceptent
> n'importe quel certificat. Le premier reste OK et le second ne regarde que la
> date, même si le certificat est autosigné, ou au nom d'un autre site. Un
> navigateur, lui, affiche une erreur à vos visiteurs. Ces deux commandes n'ont pas
> changé, pour ne pas mettre en alerte les services qui les utilisent déjà : passez
> vos services aux commandes `_verified` un par un.

- **Autorité interne** : faites une commande avec `--ca-cert` en plus :

  ```
  define command {
      command_name    check_https_interne
      command_line    $NAGIOSPLUGINSDIR$/check_curl -H $HOSTADDRESS$ -u $ARG1$ -S --sni -D --ca-cert /etc/shinken/certs/ca-interne.pem -t 10
  }
  ```

- **Site déclaré par son adresse IP** : le nom ne correspond pas, le service est
  CRITICAL. Mettez le nom DNS dans `address`.
- **Proxy** : `check_curl` passe par le proxy de la variable `https_proxy` si le poller
  a cette variable, et `check_http` ne la lit pas. Podman la copie de la machine dans
  les conteneurs. Pour un site interne, mettez son nom dans `no_proxy`.
- **`check_curl` absent** : il est dans l'image et dans le paquet
  `monitoring-plugins-basic` de Debian, mais **pas dans EPEL** (AlmaLinux et
  équivalents). Avec une autre distribution, vérifiez qu'il est dans le dossier des
  plugins avant d'utiliser ces deux commandes.

## 4. Aller plus loin

`check_curl` et `check_http` ont presque les mêmes options ; créez vos propres
commandes :

| Besoin | Options |
|---|---|
| vérifier un contenu | `-s "texte attendu"` (CRITICAL si absent), `-r <regex>` |
| code HTTP précis | `-e 200` : tout autre code est CRITICAL |
| temps de réponse | `-w 2 -c 5` (secondes) |
| suivre les redirections | `-f follow` |
| authentification HTTP | `-a utilisateur:motdepasse` (mettre le secret dans une macro de ressource) |
| autre port | `-p 8443` |

Exemple : page de santé applicative qui doit contenir `"status":"ok"` et
répondre en moins de 2 s :

```
define command {
    command_name    check_https_sante
    command_line    $NAGIOSPLUGINSDIR$/check_curl -H $HOSTADDRESS$ -S --sni -D -u $ARG1$ -s '"status":"ok"' -w 2 -c 5 -t 10
}
```

Pour une logique plus riche (analyse JSON, plusieurs étapes), écrivez un
plugin : voir l'exemple Python de [écrire un plugin](../16-ecrire-un-plugin.md).

## 5. Tester

```bash
podman-compose exec poller /usr/lib/nagios/plugins/check_curl \
    -H www.example.com -S --sni -D -C 30,14
```

> **Note** — Le site doit être résolu et joignable **depuis le conteneur
> poller**. Un nom présent seulement dans le `/etc/hosts` du serveur n'est
> pas connu des conteneurs (`podman-compose exec poller getent hosts
> www.example.com` pour vérifier).
