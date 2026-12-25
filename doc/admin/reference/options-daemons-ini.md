<!-- Page générée par doc/tools/gen_reference.py : ne pas la modifier à la main. Les textes sont dans doc/tools/reference_texts.py. -->

# Options des daemons (daemons/*.ini)

Chaque daemon, sauf l'arbiter, lit son fichier au démarrage : `schedulerd.ini`, `pollerd.ini`, `reactionnerd.ini`, `brokerd.ini`, `receiverd.ini`. Ce fichier règle le processus. Le travail du daemon se règle dans sa déclaration, lue par l'arbiter : [scheduler](objet-scheduler.md), [poller](objet-poller.md), [reactionner](objet-reactionner.md), [broker](objet-broker.md), [receiver](objet-receiver.md). Les options de l'arbiter sont dans [shinken.cfg](directives-shinken-cfg.md).

Les options s'écrivent `option=valeur` dans la section `[daemon]`. `%(workdir)s` y reprend la valeur d'une autre option. Un commentaire commence par `#` en début de ligne, ou par `;`. Une valeur invalide arrête le daemon. Redémarrer le daemon après une modification : recharger la configuration ne suffit pas.

## Options communes

La colonne « Fichier livré » est remplie quand les fichiers de `etc/daemons/` donnent une autre valeur que le défaut.

| Option | Type | Défaut | Fichier livré | Effet |
|---|---|---|---|---|
| `aggressive_memory_management` | 0 ou 1 | `0` |   | 1 = rendre régulièrement la mémoire libre au système (`malloc_trim` de la glibc). |
| `ca_cert` | texte | `/etc/shinken/certs/ca.pem` |   | Autorité qui a signé les certificats des daemons. Vide = les certificats ne sont pas vérifiés. Donner un chemin complet. |
| `daemon_enabled` | 0 ou 1 | `1` |   | 0 = le daemon s'arrête aussitôt. |
| `daemon_thread_pool_size` | entier | `16` |   | Nombre de requêtes HTTP servies en même temps. |
| `graceful_enabled` | 0 ou 1 | `0` |   | 1 = à chaque nouvelle configuration, et quand `harakiri_threshold` est dépassé, le daemon laisse la place à un nouveau processus. À réserver à un daemon lancé avec `-d`. |
| `graceful_timeout` | entier | `60` |   | Secondes laissées au nouveau processus pour prendre la suite. |
| `group` | texte | groupe courant |   | Groupe sous lequel le daemon tourne. |
| `host` | texte | `0.0.0.0` |   | Adresse sur laquelle le daemon écoute. `0.0.0.0` = toutes. |
| `http_allow_unauthenticated` | 0 ou 1 | `0` |   | 1 = répondre aussi aux requêtes sans secret. Seulement le temps d'une migration. |
| `idontcareaboutsecurity` | 0 ou 1 | `0` |   | 1 = accepter de tourner sous le compte `root`. Refusé sinon. |
| `log_backup_count` | entier | `5` |   | Nombre d'anciens journaux gardés, un par jour. 0 = tous. |
| `log_level` | niveau | `WARNING` |   | Messages écrits sur la sortie du daemon : `DEBUG`, `INFO`, `WARNING`, `ERROR` ou `CRITICAL`. Le fichier journal garde toujours INFO et plus : voir [journaux](../../exploitation/08-logs.md). |
| `max_queue_size` | entier | `0` | `100000` (`brokerd.ini`) | Nombre d'événements en attente au-delà duquel un module externe bloqué est tué et relancé. 0 = pas de limite. |
| `modules_dir` | chemin | `/var/lib/shinken/modules` |   | Dossier des modules. |
| `server_cert` | texte | `/etc/shinken/certs/server.cert` |   | Certificat du daemon. Donner un chemin complet. |
| `server_key` | texte | `/etc/shinken/certs/server.key` |   | Clé privée du certificat. Donner un chemin complet. |
| `shared_secret_file` | texte |   |   | Fichier du secret partagé. Vide = variable `SHINKEN_SHARED_SECRET_FILE`, puis `/etc/shinken/shared_secret`, puis `/var/lib/shinken/shared_secret`. Sans secret, le daemon ne répond qu'à `/ping`. |
| `use_local_log` | 0 ou 1 | `1` |   | 0 = pas de fichier journal. |
| `use_ssl` | 0 ou 1 | `0` |   | 1 = écouter en HTTPS. À régler aussi dans la déclaration du daemon. Voir [sécurité](../../exploitation/09-securite.md). |
| `user` | texte | compte courant |   | Compte sous lequel le daemon tourne. |
| `workdir` | chemin | `/var/run/shinken/` |   | Dossier de travail. Les chemins relatifs partent de là. Créé s'il n'existe pas. |

## Options dont la valeur change avec le daemon

| Option | Effet |
|---|---|
| `port` | Port TCP sur lequel le daemon écoute, le même que dans sa déclaration. |
| `pidfile` | Fichier qui contient le numéro du processus. |
| `local_log` | Fichier journal. |

| Fichier | `port` | `pidfile` | `local_log` |
|---|---|---|---|
| `schedulerd.ini` | `7768` | `schedulerd.pid` | `schedulerd.log` |
| `pollerd.ini` | `7771` | `pollerd.pid` | `pollerd.log` |
| `reactionnerd.ini` | `7769` | `reactionnerd.pid` | `reactionnerd.log` |
| `brokerd.ini` | `7772` | `brokerd.pid` | `brokerd.log` |
| `receiverd.ini` | `7773` | `receiverd.pid` | `receiverd.log` |

Un chemin relatif part de `workdir`. Les fichiers livrés donnent des chemins complets : `/var/run/shinken` pour le numéro de processus, `/var/log/shinken` pour le journal.

## Options sans effet

Le daemon les accepte, mais ne s'en sert pas. Une autre valeur que le défaut donne l'avertissement « The parameter … has no effect ».

| Option | Remarque |
|---|---|
| `hard_ssl_name_check` | Se règle dans la déclaration du daemon. |
| `http_backend` | Le serveur HTTP est toujours Cheroot. |
| `spare` | Se règle dans la déclaration du daemon. |

Retour à l'[index de la référence](README.md).
