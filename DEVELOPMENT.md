# Développement

Guide pour modifier le code de Shinken, le tester et proposer une contribution.
Lire aussi [l'architecture du code](doc/dev/architecture.md) et les autres pages du
[guide du développeur](doc/dev/README.md).

## Installer

Il faut Linux, `git`, `openssl` et Python 3.11, 3.12, 3.13 ou 3.14. Podman sert à
construire l'image et les paquets. Si `pip` doit compiler `pycurl`, il faut aussi un
compilateur et les en-têtes de libcurl et d'OpenSSL (`libcurl4-openssl-dev` et
`libssl-dev` sous Debian).

```bash
git clone <url-du-depot> shinken
cd shinken
python3 -m venv .venv
. .venv/bin/activate
pip install -e ".[dev]"
shinken-arbiter --version
```

`.[dev]` installe Shinken en mode éditable, avec les outils de test et de
construction. Travailler avec un compte ordinaire : les daemons refusent de tourner
sous `root`.

## Trouver un fichier

| Dossier | Contenu |
|---|---|
| `shinken/` | cœur : réseau, scheduler, dispatcher, commandes externes |
| `shinken/daemons/` | une classe par daemon |
| `shinken/objects/` | objets de configuration : `Host`, `Service`, `Config`… |
| `modules/` | modules chargés par les daemons : `livestatus`, `retention_pickle`… |
| `bin/` | programmes `shinken-*` |
| `cli/` | sous-commandes de `shinken` |
| `libexec/` | scripts livrés (`$PLUGINSDIR$`) : notifications, découverte |
| `etc/` | configuration livrée |
| `test/` | tests ; leurs configurations sont dans `test/etc/` |
| `integration/` | essais avec de vrais daemons, conteneurs et paquets |
| `containers/`, `deploy/` | point d'entrée de l'image, quadlets Podman |
| `packaging/`, `debian/` | paquets deb et rpm |
| `manpages/` | pages de manuel : `sources/*.rst`, et les pages écrites par `generate_manpages.py` |
| `doc/` | documentation ; `doc/tools/` : ses outils |

## Lancer les tests

Comme la CI :

```bash
cd test
pytest -ra --timeout=60 --timeout-method=signal
```

`python -m pytest -q test`, depuis la racine, donne le même résultat. La suite tourne
dans un seul processus, en trois à quatre minutes, et n'a pas besoin du réseau.

| Besoin | Commande, depuis la racine |
|---|---|
| Un fichier | `python -m pytest -q test/test_macroresolver.py` |
| Un test | `python -m pytest -q test/test_macroresolver.py -k <nom>` |
| Livestatus | `python -m pytest -q test -k livestatus` |
| HTTP et TLS entre daemons | `python -m pytest -q test -k "http or tls or gen_certs"` |
| Démarrage des daemons | `python -m pytest -q test -k "bad_start or scheduler_init or daemon"` |
| Les plus lents | `python -m pytest -q test --durations=20` |
| Les lignes jamais parcourues | `python -m pytest -q test --cov`, après `pip install pytest-cov` |

Le code qui dépend de Python doit passer sur les quatre versions, de 3.11 à 3.14. En
particulier, Python 3.14 ne crée plus ses processus par `fork` ; `shinken/__init__.py`
garde `fork`, car les processus de Shinken reçoivent des objets qui ne se sérialisent
pas (files d'attente, verrous).

### Tests ignorés

Un test ne peut être ignoré que pour une raison de `ACCEPTED_SKIPS`, dans
`test/conftest.py` : ce que la machine n'a pas (IPv6, `openssl`, systemd, un compte
ordinaire…). Toute autre raison fait échouer le test. Ne pas désactiver un test « en
attendant ».

`trustme` est obligatoire : sans lui, les tests TLS échouent au lieu d'être ignorés.

## Écrire un test

Un correctif s'accompagne d'un test qui échoue sans lui. Un nouveau fichier s'appelle
`test/test_<sujet>.py`.

### Avec une configuration

`ConfFromText` charge une configuration écrite dans le test. Elle fournit déjà la
commande `check`, la période `24x7`, le mode de notification `nw`, et les modèles
`gen-host` et `gen-service`.

```python
"""A service goes to HARD after max_check_attempts failures."""

from conf_from_text import ConfFromText


class TestHardState(ConfFromText):

    def test_second_failure_is_hard(self):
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
        self.assert_correct()
        service = self.sched.services.find_srv_by_name_and_hostname('srv-1', 'ping')
        self.scheduler_loop(1, [[service, 0, 'OK']])
        self.scheduler_loop(2, [[service, 2, 'CRITICAL - lost']])
        self.assertEqual(('CRITICAL', 'HARD'), (service.state, service.state_type))

    def test_unknown_host_is_refused(self):
        self.load("""
define service{
    use                     gen-service
    host_name               gone
    service_description     ping
}
""")
        self.assert_refused('ping', 'gone')
```

- `self.load(objets, params='…')` : `params` contient des lignes de `shinken.cfg`.
- `self.scheduler_loop(n, [[objet, code, sortie]])` : donne `n` fois ce résultat, sans
  lancer de plugin.
- `self.logs()` : tout ce qui a été journalisé.
- `self.assert_refused('a', 'b')` : la configuration est refusée, et une même ligne du
  journal contient tous ces textes.

Les anciens tests chargent un fichier de `test/etc/` avec `setup_with_file()`.

### Avec un serveur HTTP

`http_daemon_serving()` lance le vrai serveur HTTP des daemons sur un port libre, avec
un secret partagé. Les clients créés dans le bloc `with` connaissent ce secret.

```python
"""The transport keeps the accents."""

from http_test_server import http_daemon_serving

from shinken.http_client import HTTPClient


class API:
    received = None

    def receive(self, value):
        self.received = value

    receive.method = "post"


def test_accents():
    api = API()
    with http_daemon_serving(api) as port:
        HTTPClient("127.0.0.1", port).post("receive", {"value": "hôte"})
    assert api.received == "hôte"
```

`use_ssl`, `ca_cert`, `ssl_key` et `ssl_cert` l'essaient en TLS : voir
`test/test_tls_transport.py`.

### Règles

- Dans une classe `ShinkenTest`, donc aussi `ConfFromText`, l'horloge est simulée :
  `time.sleep(3600)` l'avance d'une heure, sans attendre. `time.monotonic()` reste
  réelle.
- Si un tel test lance un processus ou un thread, appeler
  `time_hacker.set_real_time()` (de `shinken_test`) dans `setUp()`.
- Prendre un port libre (`unused_local_port()`), jamais un port fixe.
- Arrêter les processus et les threads, et effacer les fichiers, avec `addCleanup()`.
- Ne pas utiliser le réseau : il n'y en a pas toujours.
- Ne pas nommer une méthode `runTest` : elle est refusée.

## Essayer avec de vrais daemons

| Commande | Ce qu'elle vérifie | Durée |
|---|---|---|
| `python integration/e2e_smoke.py` | six daemons : checks, Livestatus, mail, `nagios.cmd`, rétention | une minute |
| `python integration/e2e_smoke.py --tls` | la même chose en HTTPS, certificats vérifiés | une minute |
| `python integration/e2e_ha.py` | neuf daemons : panne et retour d'un scheduler et d'un arbiter ; puis dix : perte et retour d'une machine sur deux | quatre minutes |
| `python integration/e2e_broker.py` | six daemons : Livestatus et la page d'état quand un scheduler tombe, revient ou disparaît de la configuration | deux minutes |
| `python integration/e2e_retention.py` | sept daemons : trois schedulers avec le même fichier de rétention ; arrêts, secours, hôtes déplacés, rien n'est perdu ; un commentaire effacé par son numéro | deux à trois minutes |
| `bash integration/podman-lab.sh` | l'image : construction, six conteneurs, rechargement, arrêt | plusieurs minutes |
| `bash integration/thruk-lab.sh` | l'image et un vrai Thruk, configuré avec les exemples de [doc/thruk](doc/thruk/README.md) : pages, recherches, commandes et leur effet, droits d'un contact, rechargement, lecture seule | trois minutes, après la construction et le téléchargement de Thruk (1,4 Go) |
| `PODMAN="sudo podman" integration/quadlet-lab.sh` | les quadlets, installés comme `deploy/README.md` le dit pour un compte ordinaire, dans un Debian 13 avec systemd et Podman 5 : ping, page web, un seul mail, daemons tués, rechargement, redémarrage de la machine | dix minutes |
| `integration/packages-lab.sh` | les paquets : voir [paquets deb et rpm](packaging/README.md) | plusieurs minutes |

- `e2e_smoke.py` prend les ports habituels. Si un Shinken tourne déjà sur la machine,
  ajouter `--port-offset 10000`.
- `thruk-lab.sh` : à lancer après une modification de Livestatus ou des commandes externes. L'image
  de Thruk est donnée par son empreinte. Pour essayer une version plus récente, changer
  `THRUK_IMAGE`.
- `--keep` garde le dossier de travail, avec les journaux. Il est toujours gardé après
  un échec.
- Lancer `e2e_ha.py` après une modification du dispatcher, de la rétention ou des liens
  entre daemons, `e2e_retention.py` après une modification de la rétention ou de la
  répartition des hôtes, et `e2e_broker.py` après une modification du broker, du régénérateur ou
  de la page d'état.

### Lancer les daemons à la main

Depuis la racine du dépôt, sans rien écrire hors de `$W` :

```bash
W=$(mktemp -d)
cp -a etc "$W/etc"
mkdir "$W/run" "$W/log" "$W/lib"
sed -i -E -e "s#/var/lib/shinken/modules#$PWD/modules#" \
    -e "s#/var/(run|log|lib)/shinken#$W/\1#g" \
    "$W"/etc/shinken.cfg "$W"/etc/daemons/*.ini "$W"/etc/modules/*.cfg

export SHINKEN_SHARED_SECRET_FILE="$W/secret"
shinken-secret create                       # sans lui, les daemons refusent tout
shinken-arbiter -v -c "$W/etc/shinken.cfg"  # vérifie la configuration, sans rien lancer

for role in scheduler poller reactionner broker receiver; do
    shinken-$role -d -c "$W/etc/daemons/${role}d.ini"
done
shinken-arbiter -d -c "$W/etc/shinken.cfg"

tail -f "$W"/log/*.log
grep -h . "$W"/run/*.pid | xargs kill       # arrête tout
```

## Vérifier le code

```bash
pip install ruff==0.16.9 mypy==2.3.1        # les versions de la CI
ruff check
mypy
python -W error::SyntaxWarning -m compileall -q shinken bin cli modules libexec integration test
```

`ruff` et `mypy` se lancent sans argument : les dossiers et les règles sont dans
`pyproject.toml`.

## Changer une dépendance

Les dépendances sont dans `pyproject.toml`, et celles de la construction dans
`requirements-build.in`. L'image et les paquets installent les versions exactes de
`requirements.lock` et de `requirements-build.lock`. Après une modification, les
réécrire :

```bash
pip install uv==0.11.32
containers/lock-requirements.sh             # garde les versions encore valides
containers/lock-requirements.sh --upgrade   # prend les plus récentes
```

La CI échoue si ces fichiers ne correspondent plus à `pyproject.toml`. La commande qui
met à jour l'image de base est au début du `Containerfile`.

## Documenter

La documentation est en français, en Markdown lisible sur GitHub, sans syntaxe MkDocs.
Les pages de `doc/admin/reference/` sont générées : ne pas les modifier à la main.

```bash
python doc/tools/check_links.py             # liens et ancres
python doc/tools/gen_reference.py           # réécrit les pages de référence
python doc/tools/gen_reference.py --check   # échoue si une page n'est plus à jour
```

- Les noms, les types et les valeurs par défaut viennent du code. Les textes sont dans
  `doc/tools/reference_texts.py`.
- Une directive, une option, une commande externe ou une macro ajoutée au code sans
  texte fait échouer `gen_reference.py`. Un texte dont le nom n'existe plus aussi.
- Une directive sans effet va dans `UNREAD`, `UNREAD_CONFIG` ou `UNREAD_INI`.
  `test/test_docs.py` échoue si un fichier se met à la lire.
- Les paramètres des modules et les variables d'environnement s'ajoutent à la main,
  dans `MODULES` et `ENVIRONMENT`. `test/test_docs.py` compare leurs noms au code.
- Les exemples en Python de cette page et de
  [écrire un module](doc/dev/ecrire-un-module.md) sont exécutés par `test/test_docs.py`.
- `doc/tools/export_portail.py <dossier>` copie `doc/` au format d'un portail documentaire
  externe. Il efface d'abord la copie précédente.

Toute évolution visible d'un administrateur va aussi dans le `Changelog`.

## Ce que fait la CI

`.github/workflows/ci.yml` lance tout à chaque *pull request* :

| Job | Contenu |
|---|---|
| `compile` | compilation, un `SyntaxWarning` est une erreur ; Python 3.11 à 3.14 |
| `packaging` | sdist et wheel : construction, contenu, installation |
| `lint` | ruff, mypy, fichiers `.lock`, hadolint, shellcheck |
| `documentation` | liens, pages de référence |
| `compatibility-tests`, `legacy-suite` | les tests ; Python 3.11 à 3.14. Avec 3.13, ils doivent parcourir 80 % du code de `shinken/` |
| `debian-12-suite` | les tests avec le Python de Debian 12, plus ancien que celui de `legacy-suite` |
| `container`, `distributed-integration` | image, puis `podman-lab.sh` |
| `thruk` | `thruk-lab.sh` : l'image avec un vrai Thruk |
| `native-packages` | paquets de Debian 12, Debian 13 et AlmaLinux 10 |
| `quadlets` | générateur de quadlets de Podman 5, puis `quadlet-lab.sh` |
| `e2e` | `e2e_smoke.py`, sans et avec TLS, puis `e2e_ha.py`, `e2e_retention.py` et `e2e_broker.py` ; Python 3.13 et 3.14 |

Les actions GitHub sont données par leur commit, pas par une étiquette :
`test/test_ci_workflow.py` le vérifie.

## Conventions

- **Code, docstrings et messages de commit en anglais.** Documentation et commentaires
  de `etc/` en français.
- Commits au format conventionnel :
  `fix(scheduler): restore retention before first check`, `docs(admin): …`, `test: …`.
- Lignes de 100 caractères, expressions régulières en chaînes brutes (`r"…"`).
- Jamais de `pickle.loads` sur une donnée reçue : utiliser
  `shinken.safepickle.SafeUnpickler`.
- Jamais de secret dans le dépôt, dans une ligne de commande ou dans un journal.
- Aucune donnée réelle dans un exemple : `example.com`, `192.0.2.0/24`,
  `198.51.100.0/24`.
- Ne pas changer le numéro de version dans une contribution : il est écrit à plusieurs
  endroits. [Publier une version](doc/dev/publier-une-version.md) en donne la liste.

## Proposer une modification

1. Créer une branche depuis `modernize/podman-python3`.
2. Écrire le test, le code et la documentation.
3. Lancer la suite de tests, `ruff check`, `mypy` et les outils de la documentation.
4. Ouvrir une *pull request* qui décrit le problème, la solution et la façon de
   l'essayer. La CI doit être verte.

Voir aussi [CONTRIBUTING.rst](CONTRIBUTING.rst).
