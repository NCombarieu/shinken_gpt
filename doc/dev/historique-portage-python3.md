# Pièges du portage Python 3 (historique)

**Public :** développeur. Problèmes réels rencontrés et corrigés pendant le
portage, puis pendant les corrections de décembre 2026. À lire avant de toucher au
cœur des daemons ou à Livestatus. L'état actuel est dans
l'[état des lieux](../revue/06-etat-des-lieux.md).

## Deadlock au fork des modules externes

`BaseModule._main()` arrêtait, dans le processus fils d'un module externe,
le serveur HTTP hérité du parent ; l'arrêt attendait des threads qui
n'existent que dans le parent et bloquait indéfiniment. Symptôme : le module
annonce son démarrage puis ne fait plus rien. Le fils abandonne désormais sa
copie inerte du serveur sans l'arrêter. Même classe de bug corrigée dans
`shinken/worker.py`.

## Commandes externes perdues en silence

- `satellitelink.get_external_commands()` faisait `loads(str(octets))` sur
  des `bytes` : l'exception était avalée par un `except:` nu.
- Le broker n'avait pas de méthode `get_external_commands()` (il n'hérite
  pas de `Satellite`).
- Thruk envoie `RESTART_PROCESS`, inconnu : ajouté comme alias de
  `RESTART_PROGRAM`.

Leçon : pas de `except:` nu autour d'une désérialisation ; écrivez l'erreur dans le
journal.

## Désérialisation non protégée

Six points d'entrée réseau utilisaient `pickle` directement au lieu de
`SafeUnpickler` (résultats des pollers, broks, configuration poussée,
actions, commandes externes). Les brancher a révélé un second bug dans la
protection : les noms de modules Python 2 (`copy_reg`, `__builtin__`)
étaient importés tels quels ; une table d'alias les traduit
(`copyreg`, `builtins`).

## Restes de Python 2 sur des chemins rarement exécutés

- `long(value)` dans les commandes `CHANGE_*_MODATTR` ;
- `sys.maxint` dans la découverte ;
- `os.errno.EINTR` dans Livestatus (l'erreur masquait l'erreur d'origine) ;
- `Host.display_name` sans valeur par défaut (colonne vide dans Thruk).

Recherche systématique :

```bash
grep -rnE "\.iteritems\(|\.itervalues\(|basestring|sys\.maxint|os\.errno|raw_input\(|__metaclass__|\blong\(" \
    shinken/ modules/ --include='*.py'
```

Vérifiez chaque résultat : `basestring` est encore un alias de `str`, défini dans
`shinken/util.py`.

Cette recherche ne trouve pas tout. Ces restes n'ont été vus qu'en exécutant le code :

| Écriture de Python 2 | Effet en Python 3 | Aujourd'hui |
|---|---|---|
| `liste.sort(fonction)`, `d.keys().sort()` | `TypeError` | `key=`, `sorted()` |
| `cStringIO.StringIO()` alors que le nom désigne déjà la classe | le code qui écrit l'erreur plante, et arrête le daemon | `traceback.format_exc()` |
| `if a < b` avec `a` à `None` | `TypeError` ; vrai en Python 2 | tester `None` d'abord |
| `errnum, _ = e` sur une exception de `select` | `TypeError` | `e.errno` |

Le troisième cas est le plus sournois : Python 2 acceptait la comparaison. Une période
sans horaire valide rend `None`, et arrêtait donc le scheduler.

## `bytes` et `str`

Les frontières réseau (sockets, HTTP, sous-processus des plugins) manipulent
des `bytes` ; le reste du code des `str`. Décoder une seule fois, à la
frontière, en UTF-8 avec une politique d'erreur explicite. Dans la sortie des
plugins, les octets qui ne sont pas de l'UTF-8 sont lus en Windows-1252
(`shinken/util.py`) : les ignorer supprimait les accents des anciens plugins.

Une longueur annoncée dans un protocole se compte en octets, pas en caractères : les
réponses `fixed16` de Livestatus étaient coupées dès qu'elles contenaient un accent.

Pour couper un texte reçu en lignes, `splitlines()` coupe aussi sur des séparateurs
Unicode (`U+2028`…). Livestatus acceptait ainsi une commande cachée dans un
commentaire. Utilisez `split_lines()` de `modules/livestatus/livestatus_lines.py`.

## Expressions régulières

Les motifs sans préfixe `r''` contenant `\d`, `\s`… produisent un
`SyntaxWarning` depuis Python 3.12 et deviendront des erreurs : toujours
écrire `re.compile(r"…")`.

## Python 3.14 : `forkserver`

Sous Linux, `multiprocessing` crée désormais les processus par `forkserver` : il
sérialise ce qu'il leur donne. Shinken donne des objets vivants (serveur HTTP, verrous) :
aucun daemon ne démarrait. `shinken/__init__.py` demande donc `fork`, sauf si le
programme a déjà choisi une méthode.

## Limite de 100 Ko de Bottle

Au-dessus de `BaseRequest.MEMFILE_MAX`, 100 Ko par défaut, Bottle range un champ de
formulaire parmi les fichiers. L'argument semblait donc absent, et les configurations
réelles n'arrivaient jamais. `shinken/http_daemon.py` porte la limite à 1 Gio.

Les tests ne l'ont pas vu, car leur configuration tenait dans 100 Ko. Essayez toujours
une configuration de taille réelle.

## `umask` en octal

`UMASK = 27` est du décimal, soit `033` en octal : tous les comptes pouvaient lire les
fichiers. Écrivez `0o27`.

## Niveau de journal en cache

`logging` garde la réponse de `isEnabledFor()`. Modifier `logger.level` à la main ne
vide pas ce cache : le nouveau niveau n'avait pas d'effet. Passez toujours par
`setLevel()`.
