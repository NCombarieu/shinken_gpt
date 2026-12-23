# Paquets deb et rpm

**Public :** exploitant système qui installe Shinken sans conteneur.

Les paquets installent Shinken comme un service de la distribution : unités
systemd, compte `shinken`, configuration dans `/etc/shinken`. Le déploiement
en conteneurs reste décrit dans le
[guide de l'exploitant](../doc/exploitation/README.md).

| Paquet | Contenu |
|---|---|
| `shinken` | code et bibliothèques Python, modules, scripts, compte, secret partagé, `shinken.target`, commandes `shinken`, `shinken-healthcheck` et `shinken-secret` |
| `shinken-arbiter` | l'arbiter, **toute la configuration de la supervision**, `shinken-reload` et `shinken-discovery` |
| `shinken-poller` | le poller ; dépend des plugins de supervision |
| `shinken-scheduler`, `shinken-reactionner`, `shinken-broker`, `shinken-receiver` | un daemon chacun |

Les bibliothèques Python sont dans les paquets (environnement virtuel
`/usr/lib/shinken/venv`), pas dans ceux de la distribution. Un paquet vaut donc
pour **une seule version** de la distribution.

| Distribution | Python | État |
|---|---|---|
| Debian 13 | 3.13 | construit et installé par la CI |
| AlmaLinux 10 (et équivalents) | 3.12 | construit et installé par la CI |
| Debian 12 | 3.11 | mêmes fichiers, non vérifié par la CI |
| AlmaLinux 9 (et équivalents) | `python3.12` d'AppStream | mêmes fichiers, non vérifié par la CI |
| EL 8 | | impossible : systemd 239 ne connaît pas `Type=exec` |

SELinux en mode *enforcing* n'a pas été essayé.

## Construire

Il faut Podman et un clone du dépôt. La construction se fait dans un
conteneur neuf de la distribution visée, à partir du dernier commit :

```bash
packaging/build.sh docker.io/library/debian:13 dist/debian13
packaging/build.sh docker.io/library/almalinux:10 dist/el10
```

`REVISION=<étiquette>` construit un autre commit. `PODMAN_ARGS` ajoute des
options à `podman run`, par exemple pour un proxy.

Les dépendances viennent de `requirements.lock`, avec leurs empreintes. Sans
accès à PyPI, donnez un dossier de wheels :

```bash
PODMAN_ARGS="-v /srv/wheels:/wheels:ro,z -e PIP_NO_INDEX=1 -e PIP_FIND_LINKS=/wheels" \
    packaging/build.sh docker.io/library/debian:13 dist/debian13
```

Une nouvelle version se change à trois endroits, comparés par la construction
et par `test/test_packaging.py` : `pyproject.toml`, `debian/changelog` et
`packaging/rpm/shinken.spec`.

Pour essayer des paquets dans un conteneur avec systemd (installation, six
daemons, checks, mise à jour, suppression) :

```bash
PODMAN="sudo podman" integration/packages-lab.sh docker.io/library/debian:13 dist/debian13
```

## Installer

Tous les daemons sur une machine :

```bash
# Debian : les daemons démarrent dès l'installation
sudo apt install ./dist/debian13/*.deb

# AlmaLinux : les plugins sont dans EPEL, et une partie de leurs dépendances dans CRB
sudo dnf install epel-release
sudo dnf config-manager --set-enabled crb
sudo dnf install ./dist/el10/*.rpm
sudo systemctl enable --now shinken.target \
    shinken-{scheduler,poller,reactionner,broker,receiver,arbiter}
```

Puis vérifiez :

```bash
systemctl status 'shinken-*'
sudo -u shinken shinken-healthcheck
```

### Chemins

| Chemin | Contenu |
|---|---|
| `/etc/shinken` | configuration, `root:shinken`, fermée aux autres comptes |
| `/etc/shinken/shared_secret` | secret des daemons |
| `/var/lib/shinken` | état : rétention, historique de Livestatus |
| `/var/log/shinken` | journaux ; Shinken fait lui-même leur rotation, n'ajoutez pas logrotate |
| `/usr/lib/shinken/libexec` | scripts fournis, `$PLUGINSDIR$` |
| `/usr/local/lib/shinken/plugins-local` | vos scripts, `$LOCALPLUGINSDIR$` : dossier à créer sur les pollers et les reactionners |
| `/usr/lib/shinken/modules` | modules ; un module à vous s'ajoute par un lien vers son dossier |

La page d'état n'écoute que sur `127.0.0.1` : pour l'exposer, voir
[reverse proxy TLS](../doc/exploitation/10-reverse-proxy-tls.md).

### Commandes courantes

| Action | Commande |
|---|---|
| Vérifier la configuration | `sudo -u shinken shinken-arbiter -v -c /etc/shinken/shinken.cfg` |
| La recharger | `sudo -u shinken shinken-reload` (la vérifie d'abord) |
| Tout arrêter | `sudo systemctl stop 'shinken-*.service'` |
| Tout démarrer | `sudo systemctl start shinken.target` |
| Lire les journaux | `journalctl -u 'shinken-*' -f` |

Vérifiez la configuration avec le compte `shinken`, pas avec `root` : un
fichier que les daemons ne peuvent pas lire se voit alors tout de suite.

`systemctl stop shinken.target` arrête aussi les daemons, mais rend la main
avant la fin. Avant une sauvegarde, utilisez `'shinken-*.service'`.

## Secret partagé

Les daemons ne répondent qu'aux requêtes qui portent le secret de
`/etc/shinken/shared_secret`. Il est créé à la première installation, en
`0640 root:shinken`. Il n'est jamais remplacé : ni par une mise à jour, ni si
vous l'avez posé avant l'installation. Il n'est pas dans les paquets.

## Plusieurs machines

Installez sur chaque machine les paquets de ses daemons. Le paquet
`shinken-arbiter`, donc la configuration, ne va que sur la machine de l'arbiter.

1. Copiez le secret de l'arbiter sur les autres machines, puis redémarrez leurs
   daemons :

   ```bash
   sudo install -m 640 -o root -g shinken shared_secret /etc/shinken/shared_secret
   sudo systemctl restart shinken.target
   ```

2. Sur l'arbiter, mettez les vraies adresses dans `/etc/shinken/schedulers/`,
   `pollers/`, etc. Voir
   [architecture distribuée](../doc/admin/20-architecture-distribuee.md).
3. N'ouvrez les ports 7768 à 7773 qu'entre ces machines.
4. Le secret ne chiffre rien. Pour chiffrer (`use_ssl=1`), créez les certificats
   une fois, avec les noms des machines :

   ```bash
   sudo /usr/lib/shinken/gen-certs.sh -d /etc/shinken/certs poller1.example.com
   sudo chown root:shinken /etc/shinken/certs/server.key
   sudo chmod 640 /etc/shinken/certs/server.key
   ```

   Copiez `ca.pem`, `server.cert` et `server.key` sur chaque machine, et gardez
   `ca.key` hors ligne. Les réglages sont dans
   [etc/certs/README.md](../etc/certs/README.md).

**Tous les daemons doivent avoir la même version.**

## Mettre à jour

1. Lisez le `Changelog` de la nouvelle version.
2. Sauvegardez, daemons arrêtés :

   ```bash
   sudo systemctl stop 'shinken-*.service'
   sudo tar czf shinken-avant.tar.gz /etc/shinken /var/lib/shinken
   ```

   Cette archive contient le secret et vos mots de passe : gardez-la comme eux.
3. Installez les nouveaux paquets, sur toutes les machines, l'arbiter en dernier :

   ```bash
   sudo apt install ./*.deb        # ou : sudo dnf upgrade ./*.rpm
   sudo systemctl start shinken.target
   ```

4. Vérifiez avec `sudo -u shinken shinken-healthcheck`.

Une mise à jour garde vos fichiers de configuration, le secret et
`/var/lib/shinken`. Si un fichier a changé des deux côtés, `apt` pose la question,
et `rpm` garde le vôtre et écrit le nouveau à côté, en `.rpmnew`.

Une mise à jour de la distribution vers une nouvelle version (Debian 13 vers 14)
demande des paquets construits pour elle.

## Revenir en arrière

Gardez les paquets de la version précédente, puis, sur toutes les machines :

```bash
sudo systemctl stop 'shinken-*.service'
sudo apt install --allow-downgrades ./ancienne/*.deb    # ou : sudo dnf downgrade ./ancienne/*.rpm
sudo systemctl start shinken.target
```

Si le `Changelog` dit que le format des données a changé, remettez aussi le
`/var/lib/shinken` de la sauvegarde avant de démarrer.

## Supprimer

| Commande | Ce qui reste |
|---|---|
| `apt remove 'shinken*'` | configuration, secret, `/var/lib/shinken`, `/var/log/shinken` |
| `apt purge 'shinken*'` | le compte `shinken` et les fichiers que vous avez ajoutés dans `/etc/shinken` |
| `dnf remove 'shinken*'` | secret, `/var/lib/shinken`, `/var/log/shinken`, fichiers modifiés (en `.rpmsave`) ou ajoutés |

## Isolation des daemons

Les unités de l'arbiter, du scheduler, du broker et du receiver sont isolées
du système : ils n'écrivent que dans leurs dossiers et n'ont aucun privilège. Un
module qui écrit ailleurs demande un réglage :

```bash
sudo systemctl edit shinken-broker
# [Service]
# ReadWritePaths=/srv/exports
```

Le poller et le reactionner ne sont **pas** isolés, car ils lancent des
programmes qui ont besoin du vrai système : `sudo`, `ping`, `check_icmp`, ou un
check de disque local. Si aucun de vos plugins n'utilise `sudo` et ne surveille
la machine du poller, vous pouvez les isoler :

```bash
sudo systemctl edit shinken-poller
# [Service]
# NoNewPrivileges=yes
# CapabilityBoundingSet=CAP_NET_RAW
# AmbientCapabilities=CAP_NET_RAW
# ProtectSystem=strict
# ProtectHome=yes
# PrivateTmp=yes
```

`CAP_NET_RAW` est pour `ping` et `check_icmp`.
