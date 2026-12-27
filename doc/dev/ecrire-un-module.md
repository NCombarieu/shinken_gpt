# Écrire un module

**Public :** développeur.

Un module ajoute une fonction à un daemon sans modifier le cœur : export de données,
stockage, réception de commandes… Les modules livrés sont dans `modules/`. Les
`modules/dummy_*` sont des exemples à copier, un par daemon.

## Un module interne

```
modules/mon_module/
├── __init__.py
└── module.py
```

`__init__.py` :

```python
from .module import get_instance, properties
```

`module.py` :

```python
from shinken.basemodule import BaseModule
from shinken.log import logger

properties = {
    'daemons': ['broker'],        # daemons qui peuvent le charger
    'type': 'mon_module',         # valeur de module_type dans la configuration
    'external': False,            # True = processus séparé
}


def get_instance(mod_conf):
    """Appelée une fois par bloc « define module » de ce type."""
    return MonModule(mod_conf)


class MonModule(BaseModule):

    def __init__(self, mod_conf):
        BaseModule.__init__(self, mod_conf)
        # Les paramètres du bloc sont des attributs de mod_conf, en texte
        self.cible = getattr(mod_conf, 'cible', 'localhost')

    def init(self):
        """Appelée après le chargement, et à chaque nouvel essai."""
        logger.info("[MonModule] initialisé, cible %s", self.cible)

    def manage_service_check_result_brok(self, brok):
        """Appelée pour chaque brok de type service_check_result."""
        data = brok.data
        logger.info("[MonModule] %s/%s : %s", data['host_name'],
                    data['service_description'], data['state'])

    def quit(self):
        """Appelée quand le module est arrêté ou remplacé."""
        logger.info("[MonModule] arrêté")
```

Configuration correspondante, dans `etc/modules/mon-module.cfg` :

```
define module {
    module_name     mon-module
    module_type     mon_module
    cible           collecteur.example.com
}
```

Ajouter ensuite `mon-module` à la directive `modules` du daemon, par exemple dans
`etc/brokers/broker-master.cfg`.

- `_` et `-` se valent dans `module_type`.
- Le dossier du module doit être dans `modules_dir` du daemon qui le charge.
- Ne pas lui donner le nom d'un paquet Python installé : c'est ce paquet qui serait
  importé.

## Les trois façons de charger

Le daemon essaie d'importer **tous** les sous-dossiers de `modules_dir`, puis garde ceux
dont `properties['daemons']` contient son nom. Il essaie dans cet ordre :

| Façon | Condition | Message |
|---|---|---|
| 1. `import mon_module` | `__init__.py` fournit `properties` et `get_instance` | « Correctly loaded … as a very-new-style shinken module » |
| 2. `import mon_module.module` | `module.py` les fournit | « Correctly loaded … as an old-new-style shinken module » |
| 3. `import module`, avec le dossier ajouté à `sys.path` | ce qui reste | avertissement « Trying to load … », puis « … as a very old-style shinken module » |

Pour un nouveau module, prendre la première. Seules les deux premières permettent
`from .autre_fichier import …`. La troisième ne sert qu'aux anciens modules.

| Message | Cause |
|---|---|
| « Cannot import … » | erreur dans le code du module, ou bibliothèque absente |
| « The module type … was not found in modules! » | mauvais `module_type`, dossier absent, ou `daemons` sans ce daemon |
| « The module … raised an exception …, I remove it! » | erreur dans `get_instance()` : le module n'est pas chargé |
| « The module '…' failed to init, I will try to restart it later » | erreur dans `init()` : nouvel essai, au plus toutes les 5 secondes |

Ces messages sont dans le journal du daemon. `shinken-arbiter -v` ne vérifie que les
modules de l'arbiter.

## Interne ou externe

| | Interne (`'external': False`) | Externe (`'external': True`) |
|---|---|---|
| Exécution | dans le processus du daemon | processus fils |
| Reçoit les broks | `manage_brok()`, un par un | listes de broks dans `self.to_q` |
| Une lenteur | bloque le daemon | remplit la file du module |
| Une exception | désactive le module, qui est relancé ensuite | tue le processus, qui est relancé |
| Arrêt | `quit()` | SIGTERM, puis `do_stop()` |
| Exemples | `retention_pickle`, `status_webui` | `livestatus`, `named_pipe` |

Un module interne ne doit donc jamais attendre : pas d'appel réseau dans
`manage_brok()`. Utiliser un thread et une file, ou un module externe.

## Un module externe

Il définit `main()`, qui tourne tant que `self.interrupted` est faux :

```python
from queue import Empty

from shinken.basemodule import BaseModule
from shinken.log import logger

properties = {
    'daemons': ['broker'],
    'type': 'mon_module_externe',
    'external': True,
}


def get_instance(mod_conf):
    return MonModuleExterne(mod_conf)


class MonModuleExterne(BaseModule):

    def main(self):
        while not self.interrupted:
            try:
                broks = self.to_q.get(timeout=1)
            except Empty:
                continue
            for brok in broks:
                self.manage_brok(brok)

    def manage_host_check_result_brok(self, brok):
        logger.info("[MonModuleExterne] %s : %s", brok.data['host_name'], brok.data['state'])

    def do_stop(self):
        logger.info("[MonModuleExterne] arrêté")
```

Sa vie :

1. Le daemon crée les files `self.to_q` (daemon vers module) et `self.from_q` (module
   vers daemon), appelle `init()`, puis crée le processus par `fork`.
2. Le processus prend le titre `shinken-<daemon> module: <module_name>`, et appelle
   `main()`. SIGTERM et SIGINT mettent `self.interrupted` à vrai.
3. S'il se termine, le daemon écrit « The external module … goes down unexpectedly! » et
   le relance, `init()` comprise.
4. Si `self.to_q` contient plus de `max_queue_size` éléments (100000 dans le
   `brokerd.ini` livré), le daemon écrit « got a too high brok queue size », puis tue et
   relance le module. Un élément est la liste des broks d'un tour de boucle.
5. À l'arrêt, le daemon envoie SIGTERM, attend deux secondes, puis envoie SIGKILL.
   `main()` doit donc regarder `self.interrupted` au moins une fois par seconde.
6. Si le daemon est tué, le module meurt avec lui.

`init()` s'exécute dans le processus du daemon, avant le `fork` : ouvrir les connexions
et lancer les threads dans `main()`.

Pour envoyer quelque chose au daemon : `self.from_q.put(objet)`, avec un
`ExternalCommand` ou un `Brok`.

## Points d'accroche (hooks)

Le daemon appelle `hook_<nom>(daemon)` sur chaque module qui la définit, **dans son propre
processus**, même si le module est externe. Le scheduler se passe lui-même en argument
(`shinken.scheduler.Scheduler`). Une exception est journalisée, et le module est relancé.

| Hook | Daemon | Moment |
|---|---|---|
| `hook_read_configuration` | arbiter | fichiers lus, objets pas encore créés |
| `hook_early_configuration` | arbiter | objets créés, avant les modèles et l'héritage |
| `hook_late_configuration` | arbiter | configuration complète, juste avant sa vérification |
| `hook_load_retention` | scheduler | à chaque configuration reçue |
| `hook_load_retention` | arbiter, broker | au démarrage |
| `hook_save_retention` | scheduler | toutes les `retention_update_interval` minutes, avant une nouvelle configuration et à l'arrêt |
| `hook_save_retention` | autres daemons | à l'arrêt |
| `hook_pre_scheduler_mod_start` | scheduler | avant le démarrage des modules externes |
| `hook_get_new_actions` | scheduler | deux fois par seconde, avant de prendre les nouvelles actions : les checks planifiés, puis les notifications |
| `hook_tick` | arbiter, broker, poller, reactionner | à chaque tour de boucle |

Autres méthodes cherchées par un daemon :

| Méthode | Daemon | Rôle |
|---|---|---|
| `get_objects()` | arbiter | renvoie des objets de configuration : voir `modules/dummy_arbiter` |
| `work()` | poller, reactionner | remplace le worker, avec `'worker_capable': True` : voir `modules/dummy_poller` |

## Broks

Le broker donne chaque brok à tous ses modules. Le scheduler ne les donne qu'à ses modules
externes.

`manage_brok(brok)` appelle `manage_<type>_brok(brok)` si le module la définit. Types
courants : `initial_host_status`, `initial_service_status`, `host_check_result`,
`service_check_result`, `update_host_status`, `update_service_status`, `log`,
`program_status`. Le même objet passe à tous les modules internes : ne pas modifier
`brok.data`.

`brok.data['instance_id']` est le numéro de la configuration dont vient le brok d'un
scheduler. L'arbiter en donne une à chaque scheduler actif. Elle garde son numéro si un
scheduler de secours la reprend. Les numéros peuvent changer à un rechargement.

À un rechargement, chaque scheduler envoie `program_status`, tous ses objets, puis
`initial_broks_done`. Un hôte peut alors passer d'un scheduler à un autre : s'il manque
chez le premier, il n'est pas forcément supprimé. `shinken/misc/reloadwatch.py` dit
quand on peut l'oublier :

- quand tous les schedulers ont envoyé leurs objets ;
- sinon après 30 secondes : l'un d'eux est arrêté, ou un autre broker s'en occupe.

Dans `program_status`, `brok.data['nb_instances']` est le nombre de configurations de
l'arbiter. Elles sont numérotées à partir de 0.

`shinken/misc/regenerator.py` reconstruit les hôtes, les services et les contacts à partir
des broks. Livestatus s'en sert.

## Journal

Utiliser `shinken.log.logger`, avec le nom du module entre crochets. Les messages vont
dans le journal du daemon. Ceux d'un module externe n'y vont que par le fichier : ils
n'apparaissent pas dans l'historique de Livestatus.

## Tester

Un module se teste avec le vrai chargeur :

```python
from conf_from_text import ConfFromText

from shinken.modulesmanager import ModulesManager
from shinken.objects.module import Module


class TestMonModule(ConfFromText):

    def test_result(self):
        self.load("""
define host{
    use                     gen-host
    host_name               srv-1
}
define service{
    use                     gen-service
    host_name               srv-1
    service_description     ping
}
""")
        manager = ModulesManager('broker', '../modules', [])
        manager.set_modules([Module({'module_name': 'mon-module',
                                     'module_type': 'mon_module'})])
        manager.load_and_init()
        self.addCleanup(manager.stop_all)
        module, = manager.instances
        service = self.sched.services.find_srv_by_name_and_hostname('srv-1', 'ping')
        with self.assertLogs('Shinken', 'INFO') as logs:
            module.manage_brok(service.get_check_result_brok())
        self.assertIn('srv-1/ping : PENDING', logs.output[0])
```

Voir aussi les `test/test_mod_*.py` et
[les règles des tests](../../DEVELOPMENT.md#règles).

## Règles

- Bibliothèque standard autant que possible : toute dépendance s'ajoute à
  `pyproject.toml` et aux fichiers `.lock`
  ([changer une dépendance](../../DEVELOPMENT.md#changer-une-dépendance)).
- Écrire un fichier d'état dans un fichier temporaire, puis `os.replace()`.
- Jamais de `pickle.loads` sur une donnée reçue : `shinken.safepickle.SafeUnpickler`.
- Un nouveau module livré s'ajoute à `MODULES`, dans `doc/tools/reference_texts.py`, pour
  apparaître dans [les paramètres des modules](../admin/reference/parametres-modules.md).
