# Livestatus et stockage de l'historique

**Public :** développeur. Usage côté administrateur :
[Livestatus](../admin/26-livestatus.md). Paramètres :
[référence des modules](../admin/reference/parametres-modules.md).

## Ce qui existe

| Composant | Dossier | Rôle |
|---|---|---|
| module `livestatus` (externe) | `modules/livestatus/` | serveur TCP et socket Unix, langage de requête, état en mémoire |
| sous-module `logstore_sqlite` | `modules/logstore_sqlite/` | historique (`GET log`) dans une base SQLite |
| sous-module `logstore_null` | `modules/logstore_null/` | n'enregistre rien |

Shinken ne fournit aucun stockage MySQL, Oracle ou MongoDB.

Le module se charge dans le broker. Il accepte aussi le scheduler : il lit alors les
objets de ce scheduler seul.

## Organisation de `modules/livestatus/`

| Fichier | Rôle |
|---|---|
| `module.py` | `LiveStatus_broker` : paramètres, choix du stockage, écoute, réception des broks |
| `livestatus_regenerator.py` | reconstruit les hôtes, services et contacts à partir des broks |
| `livestatus_client_thread.py` | un thread par connexion : lecture des requêtes, envoi des réponses |
| `livestatus_obj.py` | `LiveStatus` : traite une requête complète |
| `livestatus_request.py` | découpe une requête en `GET`, `COMMAND` et attente |
| `livestatus_lines.py` | découpe le texte reçu en lignes |
| `livestatus_query.py` | exécute un `GET` |
| `livestatus_wait_query.py` | exécute `WaitCondition` et les autres en-têtes `Wait…` |
| `livestatus_command_query.py` | envoie un `COMMAND` au broker |
| `livestatus_constraints.py`, `livestatus_stack.py` | filtres et statistiques |
| `livestatus_query_cache.py`, `livestatus_query_metainfo.py` | cache des réponses, et choix des requêtes à y mettre |
| `livestatus_response.py` | sorties `csv`, `json`, `python` et `wrapped_json` |
| `livestatus_query_error.py` | erreur renvoyée au client, avec son code |
| `livestatus_counters.py`, `counter.py` | compteurs de la table `status` |
| `mapping.py` | colonnes de chaque table |
| `log_line.py` | analyse d'une ligne du journal |

## Les threads

- La boucle principale reçoit les broks et met à jour les objets. Elle enregistre aussi
  l'historique, et appelle `commit_and_rotate_log_db()` toutes les 3 secondes environ.
- Un thread attend les connexions. S'il meurt, le processus s'arrête et le broker le
  relance.
- Chaque client a son thread. Il travaille sur une copie (`copy.copy`) du stockage, avec
  sa propre connexion : il appelle `open()` au début et `close()` à la fin.

## Choix du stockage

`setup_logstore()` prend le premier qui se charge :

1. un sous-module déclaré par `modules`, dont le type commence par `logstore_` (ou
   `logstore-`). S'il y en a plusieurs, le premier répond aux requêtes ;
2. un `logstore_sqlite` construit avec `database_file`, si ce paramètre est écrit dans le
   bloc `livestatus` (ancienne forme) ;
3. `logstore_null`, avec un message dans le journal du broker ;
4. un stockage vide intégré à `module.py`, si `logstore_null` manque aussi.

Si l'ouverture de la base échoue, Livestatus continue avec le stockage vide : « Cannot open
the log store … Falling back to an empty log store ». Les hôtes, les services et les
commandes fonctionnent ; la table `log` est vide.

## Interface d'un stockage

Un stockage est un module interne ([écrire un module](ecrire-un-module.md)) avec
`'daemons': ['livestatus']` et un `type` en `logstore_…`.

| Méthode | Appelée |
|---|---|
| `load(app)` | une fois, avec le module Livestatus |
| `open()`, `close()` | par la boucle principale et par chaque client |
| `manage_log_brok(brok)` | pour chaque ligne du journal, dans `brok.data['log']` |
| `commit_and_rotate_log_db()` | toutes les 3 secondes environ |
| `add_filter(operator, attribute, reference)` | pour chaque `Filter:` d'un `GET log` |
| `add_filter_and(n)`, `add_filter_or(n)`, `add_filter_not()` | pour `And:`, `Or:` et `Negate:` |
| `get_live_data_log()` | à la fin de la requête : renvoie des `Logline` |

`get_live_data_log()` peut renvoyer trop de lignes, jamais trop peu : Livestatus applique
ensuite tous les filtres.

Facultatives :

| Méthode | Rôle |
|---|---|
| `prepare_log_db_table()` | appelée après la première ouverture. Le stockage doit alors avoir `max_logs_age`, et `log_db_do_archive()` si cette durée n'est pas nulle |
| `reset_filters()` | oublie les filtres d'une requête précédente |
| `swap_filters(stack=None)` | met de côté les filtres du `GET` pendant une attente (`WaitCondition` sur `log`) |

`modules/logstore_null/module.py` est le plus petit exemple.

## La base SQLite

- Une table `logs`, une colonne par champ de `Logline`. Sa forme est celle de la version
  Python 2 : une ancienne base se lit sans conversion, même avec du texte latin-1.
- La base courante contient le jour en cours. Au démarrage, puis chaque jour à 00:05, les
  jours précédents vont dans `<archive_path>/<nom de la base>-AAAA-MM-JJ.db`.
- Les lignes et les archives plus vieilles que `max_logs_age` sont supprimées au même
  moment. `0` = conservation sans limite.
- Une requête lit les archives des jours demandés, puis la base courante. Sans filtre sur
  `time`, elle lit **toutes** les archives.
- Pendant l'archivage, une ligne déplacée est vue une seule fois. La requête ouvre une
  transaction sur la base courante avant de chercher les archives, puis ignore dans une
  archive ce que cette transaction voit encore. Avec un autre `journal_mode` que `wal`,
  une requête de ce moment peut ne pas voir la veille.
- Une base abîmée est renommée `<database_file>.corrupt-AAAAMMJJ-HHMMSS`, et une base vide
  est créée. Le journal donne la commande de récupération : `sqlite3 <fichier> .recover`.
- L'archive est validée avant que ses lignes ne quittent la base courante, dans une seconde
  transaction : ni un disque plein ni un arrêt brutal ne perdent rien. L'archivage suivant ne
  copie que les lignes qui manquent.
- Une archive abîmée est signalée, et les lignes de son jour restent dans la base courante.
- Sans `use_aggressive_sql`, seuls les filtres sur `time` sont traduits en SQL.

## Ajouter une colonne

1. Ajouter l'entrée dans `livestatus_attribute_map` (`mapping.py`), dans la classe de
   l'objet :

   ```python
   'plugin_output': {
       'description': 'Output of the last host check',
       'function': lambda item, req: item.output,
   },
   ```

   Le type est `str`, ou `int` si le nom commence par `num_`. Pour un autre :
   `'datatype': int`, `float` ou `list`.
2. Vérifier que les broks portent l'attribut : `fill_brok` dans les `properties` ou les
   `running_properties` de la classe, dans `shinken/objects/`. `full_status` l'envoie avec
   l'état complet, `check_result` avec chaque résultat.
3. Ajouter un test de requête dans `test/test_livestatus_tables.py`.

La table `columns` se met à jour seule.

## Tester

`test/shinken_modules.py` fournit `LivestatusTest`, un Livestatus complet dans le processus
du test. `test/livestatus_testlib.py` fournit un vrai serveur et ses sockets.

```bash
cd test
python -m pytest -q test_livestatus_*.py test_logstore_*.py test_mod_livestatus.py test_mod_logstore_sqlite.py
```
