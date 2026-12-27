# Certificats

Ce dossier est monté dans les conteneurs sur `/etc/shinken/certs/`. Il ne
contient aucun certificat : **ne versionnez jamais de clé privée** (git ignore
déjà les fichiers déposés ici).

## Certificats des daemons (`use_ssl=1`)

TLS chiffre les échanges entre daemons. Il est utile avec plusieurs machines :
voir [sécurité](../../doc/exploitation/09-securite.md#chiffrer-les-échanges-tls).

### 1. Créer l'autorité et le certificat

Le script `deploy/gen-certs.sh` crée une autorité (CA) et un certificat, le même
pour tous les daemons. Il demande `openssl`. Depuis la racine du dépôt :

```bash
deploy/gen-certs.sh                         # une seule machine, conteneurs compris
deploy/gen-certs.sh poller-2 192.0.2.7      # en plus : autres noms et adresses
```

Avec les paquets deb et rpm :

```bash
sudo /usr/lib/shinken/gen-certs.sh -d /etc/shinken/certs poller1.example.com
```

| Fichier | Rôle | Durée |
|---|---|---|
| `ca.pem` | autorité, à copier sur chaque machine (`ca_cert`) | 10 ans |
| `server.cert`, `server.key` | certificat et clé des daemons, à copier sur chaque machine | 5 ans |
| `ca.key` | clé de l'autorité, inutile aux daemons | |

**Mettez tout de suite `ca.key` à l'abri, hors de cette machine** (coffre de secrets,
support débranché). Qui la lit peut fabriquer un certificat que vos daemons
acceptent.

Sur chaque autre machine, avec les paquets, après y avoir copié les trois fichiers par `scp` :

```bash
sudo install -m 644 ca.pem server.cert /etc/shinken/certs/
sudo install -m 640 -g shinken server.key /etc/shinken/certs/ && rm server.key
```

Le certificat porte toujours les noms `arbiter`, `scheduler`, `poller`,
`reactionner`, `broker`, `receiver`, `localhost` et l'adresse `127.0.0.1`.
Ajoutez tous les autres noms et adresses écrits dans `address` et dans
`satellitemap` (`pollers/`, `schedulers/`, etc.).

Le script ne remplace aucun fichier. Pour ajouter un nom ou renouveler le
certificat, supprimez `server.cert` et `server.key`, remettez `ca.key`, puis
relancez-le avec tous les noms. L'autorité ne change pas : vous pouvez remplacer
les fichiers et redémarrer une machine après l'autre.

### 2. Rendre la clé lisible par les daemons, et par eux seuls

```bash
podman unshare chown 10001:10001 etc/certs/server.key     # conteneurs sans root

sudo chown root:shinken /etc/shinken/certs/server.key     # paquets
sudo chmod 640 /etc/shinken/certs/server.key
```

### 3. Activer TLS partout en même temps

Un daemon en HTTPS ne répond plus en HTTP. Arrêtez tout, modifiez la
configuration de chaque machine, puis redémarrez tout.

- Dans `shinken.cfg` : `use_ssl=1`. Les trois chemins y sont déjà. Les daemons
  déclarés dans `arbiters/`, `schedulers/`, `pollers/`, etc. suivent, sauf si leur
  déclaration contient `use_ssl`.
- Dans **chaque** `daemons/*.ini` : `use_ssl=1`. Les trois chemins en commentaire sont
  les valeurs par défaut : ne les changez que si vos fichiers sont ailleurs.

```bash
sed -i 's/^use_ssl=0/use_ssl=1/' etc/daemons/*.ini etc/shinken.cfg
```

Un daemon qui ne trouve pas un de ces fichiers s'arrête avec
`the SSL certificate … is missing`.

Le test de santé des conteneurs lit lui-même `use_ssl` : il n'y a rien à changer
dans `compose.yaml` ni dans les quadlets.

### 4. Vérifier

```bash
podman-compose exec scheduler shinken-healthcheck --daemon auto   # conteneurs
sudo -u shinken shinken-healthcheck --daemon scheduler            # paquets
```

La réponse attendue est `OK - scheduler answers on port 7768`. Répétez pour
chaque daemon, puis cherchez `SSL` dans `arbiterd.log`.

### Ce qui est vérifié

| Contrôle | Réglage | Message en cas d'échec, dans le journal de l'arbiter |
|---|---|---|
| le certificat est signé par votre autorité | `ca_cert`, toujours actif s'il est rempli | `SSL certificate problem: …` |
| le certificat porte l'`address` du daemon | `hard_ssl_name_check 1` dans la déclaration du daemon (`pollers/*.cfg`…) | `no alternative certificate subject name matches target hostname 'poller-2'` |

Les déclarations fournies contiennent `hard_ssl_name_check 0`. **Sans cette
ligne, le nom est vérifié.** Avec une autorité qui ne sert qu'à Shinken, comme
celle du script, la vérification du nom apporte peu. Mettez `1` partout si
l'autorité signe aussi d'autres serveurs.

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
