# Journalisation

**Public :** développeur. Pour l'exploitation, voir [journaux](../exploitation/08-logs.md).

## Ce qui existe

| Mécanisme | Code | Réglage |
|---|---|---|
| logger `Shinken` : console, en texte, sur la sortie standard | `shinken/log.py` (`logger`, classe `Log`) | `log_level` des `.ini` et de `shinken.cfg` |
| fichier du daemon, renommé à minuit | `shinken/log.py` (`LogFileHandler`) | `use_local_log`, `local_log`, `log_backup_count` (5 fichiers gardés) |
| broks `log` : l'historique (alertes, notifications), lu par Livestatus | `shinken/log.py` (`BrokHandler`), puis le module `logstore_sqlite` | `etc/modules/logstore-sqlite.cfg` |
| options de la ligne de commande : niveau, JSON, second fichier | `shinken/bin_utils.py` (`add_logging_options`, `setup_logging_from_options`), `shinken/structured_logging.py` (`setup_logging`) | `--verbose`, `--debug`, `--json-logs`, `--logfile` |

Les processus créés par `fork` (workers, modules externes) écrivent dans le même
fichier : `LogFileHandler` fait en sorte qu'un seul le renomme. Sur un système de
fichiers sans verrous (`flock`), c'est toujours le daemon.

## Niveaux

| Sortie | Niveau écrit |
|---|---|
| console | `log_level`, `WARNING` par défaut |
| fichiers et broks | `log_level`, mais jamais moins que `INFO` : on cherche l'historique une fois le problème arrivé |

| Option | Effet |
|---|---|
| `--verbose` | console en `INFO`, quel que soit `log_level` |
| `--debug` | `DEBUG` partout, quel que soit `log_level` |
| `--json-logs` | console en JSON (`StructuredFormatter`), sur la sortie d'erreur ; remplace la console en texte |
| `--logfile FICHIER` | un fichier de plus, renommé à minuit lui aussi |

Un objet JSON par ligne :

```json
{"timestamp": "2026-10-31 10:00:00,123", "daemon": "shinken-scheduler",
 "level": "WARNING", "logger": "Shinken", "message": "...",
 "module": "scheduler", "function": "run", "line": 1708}
```

Il n'y a **pas** de fichier `logging.cfg` ni de variable d'environnement
pour activer le JSON.

La route `/set_log_level` change le niveau d'un daemon en marche, dans son processus
principal seulement, jusqu'au redémarrage.

## Écrire dans les journaux

```python
from shinken.log import logger

logger.info("[MonModule] démarré")
logger.warning("[MonModule] cible %s injoignable", cible)
```

- Donnez les valeurs en arguments (`logger.info("… %s", valeur)`), pas dans une
  f-string : un message filtré n'est alors pas formaté.
- Préfixez par le nom du composant entre crochets.
- Pas de secret : ni mot de passe, ni jeton, ni ligne de commande complète d'un check
  ou d'une notification (sauf en `DEBUG`).
- Un message qui peut revenir à chaque tour de boucle doit être limité. `RateLimiter`
  (`shinken/misc/common.py`) laisse passer une ligne par minute et par sujet.

`naglog_result()` (`shinken/log.py`) produit les lignes au format Nagios
(`SERVICE ALERT: …`, `HOST NOTIFICATION: …`) qui deviennent des broks `log`
et alimentent l'historique de Livestatus.
