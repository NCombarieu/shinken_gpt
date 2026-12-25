# Publier une version

**Public :** développeur qui prépare une version à installer.

Une version est **un commit étiqueté**, une image de conteneur, et les paquets deb et
rpm construits à partir de ce commit.

> **Aucune version n'a encore été publiée.** Le code annonce `2.4.3`, un numéro que le
> projet d'origine a déjà utilisé en 2016. Le propriétaire du projet doit choisir un
> nouveau numéro avant la première publication
> ([décision](decisions.md#numéro-de-version-non-choisi)).

## 1. Choisir le numéro

- **Prenez un numéro que le projet d'origine n'a jamais utilisé.** Les étiquettes git
  `2.4`, `2.4.1`… `2.4.4` sont dans ce dépôt et désignent l'ancien projet en Python 2.
  Installer l'une d'elles installe Python 2.
- Il doit être supérieur à `2.4.4`, sinon les outils de paquets croiront à un retour en
  arrière.
- Pas de version « rc » : `dpkg` classe `3.0.0rc1` **après** `3.0.0`, et la forme `~rc1`
  que `dpkg` et `rpm` comprennent n'est pas admise par Python.
- Pour la même raison, une étiquette porte un préfixe : `py3-<numéro>`.

## 2. Changer le numéro

Le numéro est écrit à la main à plusieurs endroits. `test/test_packaging.py` les compare,
sauf la partie « Statut du projet » de `README.rst` et le `Changelog`.

| Fichier | Où |
|---|---|
| `pyproject.toml` | `version =` |
| `debian/changelog` | première ligne, avec `-1` : nouvelle entrée en haut |
| `packaging/rpm/shinken.spec` | `Version:` et une entrée en haut de `%changelog` |
| `shinken/bin/__init__.py` | `VERSION` : c'est la version que les daemons affichent |
| `Containerfile` | `ARG SHINKEN_VERSION` et l'exemple en tête |
| `compose.yaml`, `.env.example` | valeur de `SHINKEN_VERSION` |
| `deploy/quadlet/*.container` | `Image=`, six fichiers |
| `integration/quadlet-lab.sh` | `VERSION=`, en tête |
| `deploy/README.md`, `plugins-local/README.md`, `doc/exploitation/04-demarrage-au-boot.md` | exemples avec le nom de l'image |
| `integration/quadlet-lab.sh` | `VERSION=` en tête |
| `manpages/sources/*.rst` | `:Version:`, puis pages à régénérer |
| `README.rst` | exemple avec le nom de l'image, et partie « Statut du projet » |
| `Changelog` | titre de la section, avec la date |

La commande suivante traite les fichiers où un simple remplacement suffit :

```bash
ancienne=2.4.3
nouvelle=<numéro>
git grep -lF "$ancienne" -- pyproject.toml shinken/bin/__init__.py Containerfile \
    compose.yaml .env.example deploy plugins-local manpages/sources \
    integration/quadlet-lab.sh doc/exploitation/04-demarrage-au-boot.md \
    | xargs sed -i "s/${ancienne//./\\.}/$nouvelle/g"
```

Modifiez ensuite à la main `debian/changelog`, `packaging/rpm/shinken.spec`,
`README.rst` et le `Changelog`. Régénérez les pages de manuel :

```bash
python3 -m venv /tmp/manpages && /tmp/manpages/bin/pip install docutils
/tmp/manpages/bin/python manpages/generate_manpages.py
```

Un oubli fait échouer `test/test_packaging.py`, sauf dans les deux textes cités
ci-dessus. Cherchez les autres mentions. Seuls le `Changelog`, les pages de `doc/` et
l'ancienne entrée des paquets doivent rester :

```bash
git grep -nF "$ancienne" -- ':!*.8'
```

## 3. Rafraîchir les dépendances

Facultatif, mais une version est le bon moment :

```bash
containers/lock-requirements.sh --upgrade      # demande uv
podman pull docker.io/library/python:3.13-slim-trixie
podman image inspect --format '{{.Digest}}' docker.io/library/python:3.13-slim-trixie
```

Mettez cette empreinte dans `ARG PYTHON_IMAGE` du `Containerfile`, et sa date dans le
commentaire au-dessus. Relisez les différences des fichiers `.lock` avant de les
enregistrer.

## 4. Écrire le Changelog

La section commence par « À LIRE AVANT UNE MISE À JOUR » : ce que l'administrateur doit
**faire**, puis ce qui change dans son installation. Dites aussi si le format des
données change : c'est ce qui décide si un retour en arrière est possible.

## 5. Vérifier

Toutes ces commandes doivent réussir. La dernière demande Podman.

```bash
( cd test && python -m pytest -ra --timeout=60 --timeout-method=signal )   # avec Python 3.11, 3.12, 3.13 et 3.14
ruff check && mypy
python doc/tools/check_links.py
python doc/tools/gen_reference.py --check
python integration/e2e_smoke.py
python integration/e2e_smoke.py --tls
python integration/e2e_ha.py                    # environ 4 minutes
python integration/e2e_retention.py             # environ 2 minutes et demie
python integration/e2e_broker.py                # environ 2 minutes
bash integration/podman-lab.sh                  # construit l'image et lance six conteneurs
bash integration/thruk-lab.sh                   # la même image, avec un vrai Thruk
PODMAN="sudo podman" integration/quadlet-lab.sh # les quadlets, avec systemd et Podman 5
```

`e2e_smoke.py` prend les ports habituels : si un Shinken tourne déjà sur la machine,
ajoutez `--port-offset 10000`. `e2e_ha.py`, `e2e_retention.py` et
`e2e_broker.py` prennent des ports libres.

Construisez et essayez les paquets de chaque distribution :

```bash
for image in debian:12 debian:13 almalinux:10; do
    packaging/build.sh "docker.io/library/$image" "dist/${image/:/}"
    PODMAN="sudo podman" integration/packages-lab.sh "docker.io/library/$image" "dist/${image/:/}"
done
```

`packaging/build.sh` construit le **dernier commit** : enregistrez vos modifications
avant.

Enfin, essayez la mise à jour avec une copie d'une vraie configuration et d'un vrai
fichier de rétention :

```bash
podman run --rm -v /chemin/etc:/etc/shinken:ro,z -e SHINKEN_CONTAINER_DNS=1 \
    localhost/shinken:<numéro> check
```

## 6. Étiqueter

```bash
git commit -am "chore(release): <numéro>"
git tag -a py3-<numéro> -m "Shinken <numéro> (Python 3)"
git push origin HEAD py3-<numéro>
```

Attendez que l'intégration continue soit verte sur ce commit avant d'annoncer la
version.

## 7. Construire ce qui sera installé

Partez du commit étiqueté, sans modification locale (`git status` vide). Reconstruisez
les paquets à partir de ce commit, avec la boucle de l'étape 5, puis :

```bash
git checkout py3-<numéro>
podman build --format docker -t localhost/shinken:<numéro> \
    --build-arg SHINKEN_VERSION=<numéro> \
    --build-arg VCS_REF=$(git rev-parse --short HEAD) \
    --build-arg SOURCE_DATE_EPOCH=$(git log -1 --format=%ct) .
podman save -o shinken-<numéro>.tar localhost/shinken:<numéro>
sha256sum shinken-<numéro>.tar dist/*/*.deb dist/*/*.rpm > SHA256SUMS
```

`--format docker` est nécessaire : sinon Podman perd le test de santé de l'image.
Sur une autre machine : `podman load -i shinken-<numéro>.tar`.

Deux constructions du même commit donnent le même code Python, mais pas forcément la
même image : les paquets Debian reçoivent les correctifs du jour. Gardez donc le fichier
que vous avez essayé, plutôt que de le reconstruire.

## Ce qui manque encore

- **Rien n'est signé** : ni l'image, ni les paquets, ni l'étiquette. `SHA256SUMS`
  détecte une copie abîmée, pas un fichier remplacé.
- **Rien n'est publié automatiquement** : la CI construit et essaie, sans garder de
  version.
- Le rpm d'AlmaLinux 9 n'a jamais été essayé.
- Le nom de la branche principale est écrit à la main dans plusieurs fichiers. Si elle
  change de nom, cherchez-les avec `git grep modernize/podman-python3`, et corrigez-les
  ensemble : sinon, les liens de l'image vers la documentation sont cassés, et la CI ne
  tourne plus sur cette branche.
