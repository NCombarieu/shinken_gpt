# Certificats

Ce dossier est monté dans les conteneurs sur `/etc/shinken/certs/`. Il ne
contient aucun certificat : **ne versionnez jamais de clé privée**. Déposez
ici vos propres fichiers, générés sur le serveur de supervision.

## Certificats des daemons (`use_ssl=1`)

Le script `deploy/gen-certs.sh` crée une autorité (CA) et le certificat que
présentent les daemons. Depuis la racine du dépôt :

```bash
deploy/gen-certs.sh                         # une seule machine, conteneurs compris
deploy/gen-certs.sh poller-2 192.0.2.7      # en plus : autres noms et adresses
```

| Fichier | Rôle |
|---|---|
| `ca.pem` | autorité, à copier sur chaque machine (`ca_cert`) |
| `server.cert`, `server.key` | certificat et clé des daemons, à copier sur chaque machine |
| `ca.key` | clé de l'autorité : à garder hors ligne, les daemons n'en ont pas besoin |

Le certificat doit porter tous les noms et adresses écrits dans `address`
(`pollers/`, `schedulers/`, etc.). Le script ne remplace aucun fichier : pour
ajouter un nom, supprimez `server.cert` et `server.key` puis relancez-le avec
`ca.key`.

Rendez ensuite la clé lisible par l'utilisateur des conteneurs uniquement
(Podman rootless) :

```bash
podman unshare chown 10001:10001 etc/certs/server.key
```

Puis activez le chiffrement partout en même temps, car un daemon en HTTPS ne
répond plus en HTTP :

- `use_ssl=1` dans `shinken.cfg` et dans chaque `daemons/*.ini` ;
- `use_ssl 1` dans chaque daemon déclaré (`arbiters/`, `schedulers/`,
  `pollers/`, `reactionners/`, `brokers/`, `receivers/`) ;
- en conteneur, l'option `--ssl` de `shinken-healthcheck` dans le test de
  santé (`healthcheck` de `compose.yaml`, ou `HealthCmd=` des quadlets).

Les chemins par défaut (`/etc/shinken/certs/ca.pem`, `server.cert` et
`server.key`) conviennent. Un certificat signé par une autre autorité est
refusé ; `hard_ssl_name_check 1` dans la déclaration d'un daemon exige aussi
que son certificat porte son `address`. Voir
[doc/exploitation/09-securite.md](../../doc/exploitation/09-securite.md).

## Certificats NRPE (TLS client)

Pour un agent NRPE 4 qui exige un certificat client, déposez par exemple
`nrpe-client.key`, `nrpe-client.crt` et `ca.crt`, signés par l'autorité de vos
agents, puis déclarez une commande dédiée :

```
define command {
    command_name    check_nrpe_tls
    command_line    $NAGIOSPLUGINSDIR$/check_nrpe -H $HOSTADDRESS$ -t 9 -u -c $ARG1$ \
                    -K /etc/shinken/certs/nrpe-client.key \
                    -C /etc/shinken/certs/nrpe-client.crt \
                    -A /etc/shinken/certs/ca.crt
}
```

Voir [doc/admin/recettes/linux-nrpe.md](../../doc/admin/recettes/linux-nrpe.md).
