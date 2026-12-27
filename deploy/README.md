# Démarrage automatique au boot (quadlets Podman)

`podman-compose` ne relance aucun conteneur après un redémarrage de l'hôte.
Les fichiers de `deploy/quadlet/` décrivent la même pile que `compose.yaml`
sous forme d'unités systemd générées par Podman (quadlets, Podman ≥ 5.0).

## Installation (utilisateur non root)

Avant de commencer,
[préparez un Podman sans root](../doc/exploitation/01-installation.md#préparer-un-podman-sans-root) :
sans cela, sur certaines machines, les pings échouent et chaque démarrage attend 90
secondes. Lancez ces commandes dans une session ouverte avec ce compte (`ssh`), et non
après `su` :

```sh
# 1. Configuration et scripts maison dans ~/shinken (chemins utilisés par les quadlets)
mkdir -p ~/shinken
cp -a etc plugins-local ~/shinken/

# 2. Image versionnée
podman build --format docker -t localhost/shinken:2.4.3 -t localhost/shinken:latest \
    --build-arg VCS_REF=$(git rev-parse --short HEAD) .

# 3. Quadlets
mkdir -p ~/.config/containers/systemd
cp deploy/quadlet/* ~/.config/containers/systemd/
systemctl --user daemon-reload
# Facultatif, récepteur des résultats passifs par SSH (doc/admin/recettes/passif-ssh.md) :
# cp deploy/quadlet-passive/* ~/.config/containers/systemd/

# 4. Démarrage, et démarrage au boot sans session ouverte
systemctl --user start shinken-arbiter.service   # démarre aussi les satellites
loginctl enable-linger "$USER"
```

Les unités sont générées à partir des fichiers (`systemctl --user cat
shinken-poller.service` pour voir le résultat) : il n'y a pas de
`systemctl enable`, la section `[Install]` suffit.

## Exploitation

| Action | Commande |
|---|---|
| État | `systemctl --user status 'shinken-*'` ; `podman ps` (colonne health) |
| Logs | `journalctl --user -u shinken-scheduler -f` |
| Valider la configuration | `podman run --rm -v ~/shinken/etc:/etc/shinken:ro,z -e SHINKEN_CONTAINER_DNS=1 localhost/shinken:2.4.3 check` |
| Recharger la configuration | `podman exec shinken-arbiter shinken-reload` (la vérifie d'abord ; en cas d'erreur, rien n'est arrêté) |
| Modules du broker modifiés | `podman exec shinken-arbiter shinken-reload`, **puis** `systemctl --user restart shinken-broker` |
| Arrêt complet | `systemctl --user stop 'shinken-*'` |

## Adapter

- **Version de l'image** : `Image=localhost/shinken:2.4.3` dans chaque
  `.container`. Pour une mise à jour, construisez la nouvelle version, changez
  la ligne, puis `systemctl --user daemon-reload` et redémarrez les unités ;
  l'ancienne image reste disponible pour revenir en arrière.
- **Fuseau horaire** : `Environment=TZ=Europe/Paris`.
- **Chemins** : `%h/shinken/etc` et `%h/shinken/plugins-local` (`%h` = répertoire
  personnel). En root, placez les fichiers dans `/etc/containers/systemd/`
  et remplacez `%h` par un chemin absolu.
- **Ports publiés** : `PublishPort=` du broker (127.0.0.1 uniquement par défaut ;
  ne publiez jamais Livestatus sur une interface publique).
- **Daemons supplémentaires** (par exemple `poller-2`) : copiez
  `shinken-poller.container` en `shinken-poller-2.container` et mettez
  `ContainerName=shinken-poller-2` et `PodmanArgs=--network-alias=poller-2` :
  l'entrypoint remplace l'adresse `localhost` d'un daemon par son nom.
- **Limites** : `PidsLimit=` (processus et threads) et `PodmanArgs=--memory=`.
  Un conteneur qui dépasse sa mémoire est arrêté, puis relancé par systemd.
  Valeurs et dimensionnement :
  [processus et ressources](../doc/exploitation/12-processus-et-ressources.md#limites-des-conteneurs).
- **Écriture** : l'image est en lecture seule. Un conteneur n'écrit que dans les
  deux volumes, `/tmp` et `/run/shinken`. Un module qui écrit ailleurs demande un
  `Volume=` de plus.

## Secret partagé

Un daemon ne répond qu'aux requêtes qui portent le secret partagé. Sur une seule
machine, il n'y a rien à faire : le premier conteneur démarré crée
`shared_secret` dans le volume `shinken-data`, commun aux six. **Ce volume doit
donc rester commun.**

Avec plusieurs machines, tous les daemons doivent recevoir le même secret : voir
[copier le secret](../doc/exploitation/09-securite.md#copier-le-secret-sur-chaque-machine),
avec les lignes `Secret=` à ajouter aux quadlets.

## Test de santé

Le test de l'image (`shinken-healthcheck --daemon auto`) vérifie que chaque
daemon répond, que sa boucle principale tourne et qu'il a un secret partagé. Celui du
broker exige aussi une réponse de Livestatus. Avec `Notify=healthy`, l'arbiter ne démarre
qu'une fois les satellites sains, sauf le broker, qui n'a pas ce réglage : une panne de
Livestatus ne doit pas arrêter la supervision.

Un daemon dont la boucle n'a pas tourné depuis 180 secondes devient *unhealthy*.
Pour changer ce délai (0 = pas de contrôle), dans la section `[Container]` :

```ini
Environment=SHINKEN_MAX_LOOP_AGE=600
```

Podman ne redémarre **pas** un conteneur *unhealthy*, sauf si vous ajoutez
`HealthOnFailure=stop` au quadlet : systemd le relance alors. Détails et précautions :
[surveiller Shinken](../doc/exploitation/07-surveiller-shinken.md#santé-des-conteneurs).
