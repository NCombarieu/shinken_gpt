<!-- Page générée par doc/tools/gen_reference.py : ne pas la modifier à la main. Les textes sont dans doc/tools/reference_texts.py. -->

# Variables d'environnement

Variables lues par les daemons, leurs outils et le conteneur au démarrage. Pour les régler dans un déploiement, et pour celles du fichier `.env` (ports, limites), voir [configuration du déploiement](../../exploitation/02-configuration.md).

Une variable à 0 ou 1 accepte aussi `true`, `yes`, `on`, `false`, `no` et `off`. Une autre valeur arrête le conteneur.

| Variable | Lue par | Défaut | Effet |
|---|---|---|---|
| `TZ` | tous les programmes | fuseau du système | Fuseau horaire (`Europe/Paris`). |
| `SHINKEN_SHARED_SECRET_FILE` | daemons, `shinken-secret`, conteneurs |   | Fichier du secret partagé. L'option `shared_secret_file` passe avant. |
| `SHINKEN_CONFIG` | conteneurs, `shinken-reload`, `shinken-healthcheck` | `/etc/shinken` | Dossier de la configuration. |
| `SHINKEN_DATA_DIR` | conteneurs | `/var/lib/shinken` | Dossier où le conteneur crée le secret partagé, s'il n'y en a pas. |
| `SHINKEN_CONTAINER_DNS` | conteneurs | `0` ; `1` dans `compose.yaml` et les quadlets | 1 = au démarrage, copier la configuration dans `SHINKEN_RUNTIME_CONFIG` et l'adapter : adresses des daemons, dossier des modules, adresses d'écoute. Les cinq variables suivantes ne servent que dans ce cas. |
| `SHINKEN_RUNTIME_CONFIG` | conteneurs, `shinken-healthcheck` | `/tmp/shinken-config` | Dossier de la configuration adaptée. Il est effacé à chaque démarrage. |
| `SHINKEN_STATUS_WEBUI` | conteneurs | `0` ; `1` dans `compose.yaml` et les quadlets | 1 = ajouter le module `status-webui` aux brokers. |
| `SHINKEN_MODULES_DIR` | conteneurs | `/usr/local/lib/shinken/modules` | Dossier des modules, écrit dans la configuration de tous les daemons. |
| `SHINKEN_LIVESTATUS_HOST` | conteneurs | `0.0.0.0` | Adresse d'écoute de Livestatus dans le conteneur. |
| `SHINKEN_STATUS_WEBUI_HOST` | conteneurs | `0.0.0.0` | Adresse d'écoute de `status-webui` dans le conteneur. |
| `SHINKEN_PASSIVE_LIVESTATUS` | conteneur `passive-ssh` | `broker:50000` | Livestatus (`hôte:port`) où le récepteur SSH envoie les résultats passifs (doc/admin/recettes/passif-ssh.md). |
| `SHINKEN_ROLE` | `shinken-healthcheck` |   | Daemon à tester, quand la commande n'a pas d'argument. |
| `SHINKEN_MAX_LOOP_AGE` | `shinken-healthcheck` | `180` | Secondes depuis le dernier tour de la boucle principale, au-delà desquelles le daemon est déclaré bloqué. |
| `MALLOC_ARENA_MAX` | scheduler | `2` en conteneur et avec les paquets | Nombre de réserves de mémoire libre de la bibliothèque C. Sans limite, la mémoire du scheduler grossit à chaque rechargement. |
| `SHINKEN_SMB_PASSWORD` | `libexec/discovery/windows_shares_discovery_runner.py` |   | Mot de passe Windows, pour ne pas l'écrire dans la ligne de commande. |

Retour à l'[index de la référence](README.md).
