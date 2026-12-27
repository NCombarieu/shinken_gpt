# Paquets deb et rpm

**Public :** qui construit les paquets de Shinken, ou adapte les unités systemd.

Installer, mettre à jour, revenir en arrière, plusieurs machines, ce qui a été essayé
ou non : [installation native](../doc/exploitation/14-installation-native.md), dans la
documentation du dépôt.

| Dossier | Contenu |
|---|---|
| `build.sh` | construit les paquets d'une distribution dans un conteneur neuf |
| `stage.sh` | installe Shinken dans un dossier : la partie commune aux deb et aux rpm |
| `systemd/` | les six unités et `shinken.target` |
| `sysusers.d/`, `tmpfiles.d/` | compte `shinken`, dossiers |
| `rpm/shinken.spec` | description des rpm |
| `../debian/` | description des deb ; ses fichiers `.install` servent aussi aux rpm |

## Construire

Il faut Podman et un clone du dépôt. Les sources sont le dernier commit, sans vos
modifications locales :

```bash
packaging/build.sh docker.io/library/debian:13 dist/debian13
packaging/build.sh docker.io/library/almalinux:10 dist/el10
```

| Variable | Effet |
|---|---|
| `REVISION` | un autre commit ou une étiquette à construire |
| `PODMAN` | la commande, `podman` par défaut |
| `PODMAN_ARGS` | options ajoutées à `podman run`, par exemple `--network host -e https_proxy` pour un proxy |

Les dépendances viennent de `requirements.lock`, avec leurs empreintes. Sans
accès à PyPI, donnez un dossier de wheels :

```bash
PODMAN_ARGS="-v /srv/wheels:/wheels:ro,z -e PIP_NO_INDEX=1 -e PIP_FIND_LINKS=/wheels" \
    packaging/build.sh docker.io/library/debian:13 dist/debian13
```

## Changer de version

Une nouvelle version se change à trois endroits, comparés par la construction
et par `test/test_packaging.py` : `pyproject.toml`, `debian/changelog` et
`packaging/rpm/shinken.spec`. La liste complète des fichiers à modifier est dans
[publier une version](../doc/dev/publier-une-version.md).

## Essayer

Dans un conteneur avec systemd : installation, six daemons, checks, rechargement, mise
à jour, suppression.

```bash
PODMAN="sudo podman" integration/packages-lab.sh docker.io/library/debian:13 dist/debian13
```

Un second dossier contient les paquets d'une autre version : le script fait alors la
mise à jour vers eux, puis le retour arrière. `sudo` est nécessaire, car l'isolation
des unités demande root.

## Isoler le poller et le reactionner

Ces deux unités ne sont pas isolées, car leurs plugins ont besoin de `sudo`, de `ping`,
de `check_icmp` ou des disques de la machine. Si aucun des vôtres n'utilise `sudo` ni
ne surveille la machine du poller :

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

`CAP_NET_RAW` est pour `ping` et `check_icmp`. Faites de même pour
`shinken-reactionner`.
