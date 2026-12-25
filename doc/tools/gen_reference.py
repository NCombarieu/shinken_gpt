#!/usr/bin/env python3
"""Generate the configuration reference pages of doc/admin/reference/.

The names, the types and the default values are read from the code itself (``properties``
of the configuration objects and of the daemons, ``macros`` of the macro resolver and of
the objects, ``ExternalCommandManager``), so the reference cannot drift from what the
daemons really accept. The French texts are in reference_texts.py.

The generation fails when a name of the code has no text, or when a text describes a name
that is gone. The pages do not depend on the account nor on the machine that writes them.

Usage (from the repository root, with the dependencies of Shinken installed)::

    python doc/tools/gen_reference.py            # rewrite the pages
    python doc/tools/gen_reference.py --check    # exit 1 if a page is stale
"""

import argparse
import configparser
import inspect
import os
import re
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import reference_texts as texts  # noqa: E402

from shinken.daemon import Daemon  # noqa: E402
from shinken.daemons.brokerdaemon import Broker  # noqa: E402
from shinken.daemons.pollerdaemon import Poller  # noqa: E402
from shinken.daemons.reactionnerdaemon import Reactionner  # noqa: E402
from shinken.daemons.receiverdaemon import Receiver  # noqa: E402
from shinken.daemons.schedulerdaemon import Shinken  # noqa: E402
from shinken.external_command import ExternalCommandManager  # noqa: E402
from shinken.macroresolver import MacroResolver  # noqa: E402
from shinken.notification import Notification  # noqa: E402
from shinken.objects.config import Config  # noqa: E402
from shinken.property import UnusedProp, none_object  # noqa: E402

OUT_DIR = os.path.join(ROOT, 'doc', 'admin', 'reference')

HEADER = ("<!-- Page générée par doc/tools/gen_reference.py : ne pas la modifier à la main. "
          "Les textes sont dans doc/tools/reference_texts.py. -->\n")

BACK = "Retour à l'[index de la référence](README.md)."

MINUTES = ("Les durées en minutes sont comptées en unités de `interval_length` secondes "
           "([shinken.cfg](directives-shinken-cfg.md)) : 60 par défaut.")

TYPE_NAMES = {
    'StringProp': 'texte',
    'ToGuessProp': 'texte',
    'PathProp': 'chemin',
    'AddrProp': 'adresse',
    'IntegerProp': 'entier',
    'FloatProp': 'décimal',
    'BoolProp': '0 ou 1',
    'CharProp': 'caractère',
    'ListProp': 'liste',
    'IntListProp': "liste d'entiers",
    'DictProp': 'liste',
    'LogLevelProp': 'niveau',
}

# The daemons that have a file in etc/daemons, in the order of the pages
INI_DAEMONS = [('schedulerd', Shinken), ('pollerd', Poller), ('reactionnerd', Reactionner),
               ('brokerd', Broker), ('receiverd', Receiver)]


class ReferenceError(Exception):
    """A text is missing, or describes something that does not exist."""


def same_names(what, in_code, in_texts):
    """Refuse a name of the code without a text, and a text without its name."""
    missing = sorted(set(in_code) - set(in_texts))
    unknown = sorted(set(in_texts) - set(in_code))
    if missing:
        raise ReferenceError('%s: no text in reference_texts.py for %s'
                             % (what, ', '.join(missing)))
    if unknown:
        raise ReferenceError('%s: described in reference_texts.py, but not in the code: %s'
                             % (what, ', '.join(unknown)))


# --------------------------------------------------------------------------- Markdown

def code(value):
    """Return ``value`` as a code span."""
    if '`' in value:
        return '`` %s ``' % value
    return '`%s`' % value


def code_list(names):
    """Return a code span for each of the names, which are separated by commas."""
    return ', '.join(code(name) for name in names.split(', '))


def table(titles, rows):
    """Return the lines of a table. Even in a code span, a `|` would start a new cell."""
    lines = ['| %s |' % ' | '.join(titles), '|%s' % ('---|' * len(titles))]
    return lines + ['| %s |' % ' | '.join(
        cell.replace('|', '\\|') or ' ' for cell in row) for row in rows]


def page(title, *parts):
    """Join the parts, a text or a list of lines, with an empty line between them."""
    blocks = [HEADER, '# %s' % title] + [part if isinstance(part, str) else '\n'.join(part)
                                         for part in parts if part] + [BACK]
    return '\n\n'.join(block.strip('\n') for block in blocks) + '\n'


# ------------------------------------------------------------------------- directives

def fmt_type(prop):
    return TYPE_NAMES[prop.__class__.__name__]


def fmt_default(prop, absent=None):
    """Return the default value of a property, or the text that tells what replaces it."""
    if absent is not None:
        return absent
    if prop.default is none_object:
        return '**obligatoire**'
    value = prop.default
    if value is None or value == {}:
        return ''
    if isinstance(value, bool):
        value = '1' if value else '0'
    if isinstance(value, (list, tuple)):
        value = ','.join(str(v) for v in value)
    value = str(value)
    return code(value) if value else ''


def documented(cls):
    """Return the properties of a class that an administrator can write in a file."""
    return {name: prop for name, prop in cls.properties.items()
            if not name.startswith(('_', '$')) and name not in texts.INTERNAL}


def describe(obj_type, name):
    return texts.DESCRIPTIONS.get('%s:%s' % (name, obj_type), texts.DESCRIPTIONS.get(name))


def object_rows(obj_type, cls):
    """Return the rows of the directives that are read, then of the ones that are not."""
    properties = documented(cls)
    unread = texts.UNREAD.get(obj_type, set())
    absent = texts.ABSENT.get(obj_type, {})
    for what, names in (('UNREAD', unread), ('ABSENT', absent)):
        unknown = sorted(set(names) - set(properties))
        if unknown:
            raise ReferenceError('%s of %s: not a directive: %s'
                                 % (what, obj_type, ', '.join(unknown)))
    # address0 to address31 are one row
    more_addresses = [name for name in properties
                      if obj_type == 'host' and re.match(r'address\d+$', name)]
    read, not_read = [], []
    for name in sorted(properties, key=lambda n: (n[0].isdigit(), n)):
        prop = properties[name]
        if name in more_addresses:
            if name != 'address0':
                continue
            name = 'address0 … address31'
            assert len(more_addresses) == 32
        if name in unread:
            note = texts.UNREAD_NOTES.get('%s:%s' % (name, obj_type),
                                          texts.UNREAD_NOTES.get(name, ''))
            not_read.append((code(name), note))
            continue
        text = describe(obj_type, name)
        if text is None:
            raise ReferenceError('%s: no text for the directive %s' % (obj_type, name))
        read.append((code(name), fmt_type(prop), fmt_default(prop, absent.get(name)), text))
    return read, not_read


def page_object(obj_type, title, cls):
    read, not_read = object_rows(obj_type, cls)
    intro = ("Directives d'un bloc `define %s { ... }`. La colonne « Défaut » dit ce que vaut "
             "une directive absente ; vide = rien. « Obligatoire » : sans elle, "
             "la configuration est refusée. Elle peut venir d'un modèle (`use`)." % obj_type)
    customs = ("Une directive qui commence par `_` est une macro personnalisée : voir "
               "[macros](macros.md)." if obj_type in ('host', 'service', 'contact') else '')
    uses_minutes = any(row[3].startswith('Minutes') for row in read)
    parts = [intro, texts.NOTES.get(obj_type, ''), MINUTES if uses_minutes else '', customs,
             table(['Directive', 'Type', 'Défaut', 'Effet'], read)]
    if not_read:
        warned = ', '.join(code(name) for name, prop in sorted(documented(cls).items())
                           if not prop.managed)
        parts += ['## Directives sans effet',
                  "Shinken les accepte, mais rien ne les lit." + (
                      " `shinken-arbiter -v` avertit quand la valeur de %s demande autre chose "
                      "que ce qui est toujours fait." % warned if warned else ''),
                  table(['Directive', 'Remarque'], not_read)]
    return page(title, *parts)


def page_config():
    properties = documented(Config)
    dropped = {name for name, prop in properties.items() if isinstance(prop, UnusedProp)}
    in_files = [row[0] for row in texts.FILE_DIRECTIVES]
    same_names('shinken.cfg', set(properties) - dropped - set(in_files),
               set(texts.CONFIG_DESCRIPTIONS) | set(texts.UNREAD_CONFIG)
               | (set(texts.MISSING_MODULE_CONFIG) - dropped))
    read = [(code(name), fmt_type(properties[name]),
             fmt_default(properties[name], texts.CONFIG_ABSENT.get(name)), text)
            for name, text in sorted(texts.CONFIG_DESCRIPTIONS.items())]
    files = [(code(name), type_name, text) for name, type_name, text in texts.FILE_DIRECTIVES]
    missing = [(code(name), code(module)) for name, module
               in sorted(texts.MISSING_MODULE_CONFIG.items(), key=lambda item: item[::-1])]
    return page(
        'Directives de shinken.cfg',
        "Paramètres globaux, lus par l'arbiter. Il en transmet une partie aux autres daemons. "
        "Ils s'écrivent `directive=valeur`, hors d'un bloc `define`, dans `shinken.cfg` ou dans "
        "un fichier qu'il charge. La colonne « Défaut » dit ce que vaut une directive absente ; "
        "vide = rien. Elle peut différer de la valeur écrite dans le `shinken.cfg` livré.",
        "Un paramètre inconnu donne l'avertissement « Guessing the property … type ». Une valeur "
        "invalide fait refuser la configuration.",
        '## Fichiers à charger',
        "Ces directives ne sont suivies que dans le fichier donné à l'arbiter (`-c`), pas dans "
        "les fichiers qu'il charge. Un chemin relatif part du dossier de ce fichier. Un fichier "
        "ou un dossier absent ou illisible fait refuser la configuration.",
        table(['Directive', 'Type', 'Effet'], files),
        "Une ligne `$NOM$=valeur` crée la macro `$NOM$`, utilisable dans toutes les commandes : "
        "voir [macros](macros.md). Les plus connues sont `$USER1$` à `$USER256$`.",
        '## Directives prises en compte',
        table(['Directive', 'Type', 'Défaut', 'Effet'], read),
        '## Directives sans effet',
        "Shinken les accepte, mais rien ne les lit. `shinken-arbiter -v` les nomme sous "
        "l'avertissement « The following parameter(s) are not currently managed ».",
        table(['Directive', 'Remarque'], [(code(name), note) for name, note
                                          in sorted(texts.UNREAD_CONFIG.items())]),
        '## Directives qui demandent un module absent',
        "Chacune ajoute aux brokers, ou aux schedulers pour `state_retention_file`, un module que "
        "cette version ne contient pas. L'arbiter écrit « The module … is autogenerated », puis "
        "le daemon « The module type … was not found in modules! ». À retirer, sauf si vous avez "
        "installé ce module dans `modules_dir`.",
        table(['Directive', 'Type du module'], missing),
        '## Paramètres Nagios abandonnés',
        "Shinken les ignore et écrit « The parameter … is useless and can be removed from the "
        "configuration », sauf avec `disable_old_nagios_parameters_whining=1`.",
        ', '.join(code(name) for name in sorted(dropped - set(texts.MISSING_MODULE_CONFIG))) + '.')


# --------------------------------------------------------------------- daemons/*.ini

def shipped_ini(name):
    """Return the options of a file of etc/daemons, with the values that it sets."""
    parser = configparser.ConfigParser(interpolation=None, inline_comment_prefixes=(';',),
                                       strict=False)
    path = os.path.join(ROOT, 'etc', 'daemons', name + '.ini')
    with open(path, encoding='utf-8') as handle:
        parser.read_file(handle)
    return dict(parser['daemon'])


def page_ini():
    own = {'pidfile', 'port', 'local_log'}
    shipped = {name: shipped_ini(name) for name, _ in INI_DAEMONS}
    properties = {}
    for name, cls in INI_DAEMONS:
        properties.update(cls.properties)
        if set(cls.properties) != set(Daemon.properties) | own:
            raise ReferenceError('%s has options of its own' % name)
    same_names('daemons/*.ini', properties, set(texts.INI_DESCRIPTIONS) | set(texts.UNREAD_INI))

    common, not_read = [], []
    for name in sorted(properties):
        if name in own:
            continue
        if name in texts.UNREAD_INI:
            not_read.append((code(name), texts.UNREAD_INI[name]))
            continue
        prop = properties[name]
        default = fmt_default(prop, texts.INI_ABSENT.get(name))
        # The value written in the files, and the files that have it if there are others
        files = {}
        for daemon, ini in shipped.items():
            if name in ini and code(ini[name].rstrip('/')) != default.replace('/`', '`'):
                files.setdefault(code(ini[name]), []).append(code(daemon + '.ini'))
        written = ', '.join(value if len(daemons) == len(shipped)
                            else '%s (%s)' % (value, ', '.join(daemons))
                            for value, daemons in files.items())
        common.append((code(name), fmt_type(prop), default, written,
                       texts.INI_DESCRIPTIONS[name]))
    each = [(code(name + '.ini'),) + tuple(
        fmt_default(cls.properties[option]) for option in ('port', 'pidfile', 'local_log'))
        for name, cls in INI_DAEMONS]
    return page(
        'Options des daemons (daemons/*.ini)',
        "Chaque daemon, sauf l'arbiter, lit son fichier au démarrage : `schedulerd.ini`, "
        "`pollerd.ini`, `reactionnerd.ini`, `brokerd.ini`, `receiverd.ini`. Ce fichier règle le "
        "processus. Le travail du daemon se règle dans sa déclaration, lue par l'arbiter : "
        "[scheduler](objet-scheduler.md), [poller](objet-poller.md), "
        "[reactionner](objet-reactionner.md), [broker](objet-broker.md), "
        "[receiver](objet-receiver.md). Les options de l'arbiter sont dans "
        "[shinken.cfg](directives-shinken-cfg.md).",
        "Les options s'écrivent `option=valeur` dans la section `[daemon]`. `%(workdir)s` y "
        "reprend la valeur d'une autre option. Un commentaire commence par `#` en début de "
        "ligne, ou par `;`. Une valeur invalide arrête le daemon. Redémarrer le daemon après une "
        "modification : recharger la configuration ne suffit pas.",
        '## Options communes',
        "La colonne « Fichier livré » est remplie quand les fichiers de `etc/daemons/` donnent "
        "une autre valeur que le défaut.",
        table(['Option', 'Type', 'Défaut', 'Fichier livré', 'Effet'], common),
        '## Options dont la valeur change avec le daemon',
        table(['Option', 'Effet'],
              [(code(name), texts.INI_DESCRIPTIONS[name]) for name in ('port', 'pidfile',
                                                                       'local_log')]),
        table(['Fichier', '`port`', '`pidfile`', '`local_log`'], each),
        "Un chemin relatif part de `workdir`. Les fichiers livrés donnent des chemins complets : "
        "`/var/run/shinken` pour le numéro de processus, `/var/log/shinken` pour le journal.",
        '## Options sans effet',
        "Le daemon les accepte, mais ne s'en sert pas. Une autre valeur que le défaut donne "
        "l'avertissement « The parameter … has no effect ».",
        table(['Option', 'Remarque'], not_read))


# --------------------------------------------------------------------------- modules

def page_modules():
    here = sorted(name for name in os.listdir(os.path.join(ROOT, 'modules'))
                  if os.path.isfile(os.path.join(ROOT, 'modules', name, 'module.py')))
    same_names('modules', here, [module['dir'] for module in texts.MODULES]
               + list(texts.EXAMPLE_MODULES))
    parts = [
        "Paramètres des modules livrés. Ils s'écrivent dans le bloc `define module` du module, "
        "avec `module_name` et `module_type` : voir [module](objet-module.md). Les fichiers sont "
        "dans `etc/modules/`. L'arbiter les lit et envoie les paramètres au daemon : après une "
        "modification, redémarrer l'arbiter, puis le daemon qui charge le module.",
        "Aucun autre module n'est livré. En particulier, `webui`, `syslog`, `simple_log`, "
        "`graphite` et `nsca` n'existent pas dans cette version."]
    for module in texts.MODULES:
        if not os.path.isfile(os.path.join(ROOT, 'etc', 'modules', module['file'])):
            raise ReferenceError('no file etc/modules/%s' % module['file'])
        parts += ['## %s' % module['type'].replace('_', '\\_'), module['text'],
                  "Fichier : `etc/modules/%s`. Chargé par : %s." % (module['file'],
                                                                    module['daemon'])]
        if module['params']:
            parts.append(table(['Paramètre', 'Défaut', 'Effet'], [
                (code_list(names), default, text) for names, default, text in module['params']]))
        else:
            parts.append("Aucun paramètre.")
    parts += ['## Modules d\'exemple',
              "Les modules %s servent de modèle aux développeurs : voir "
              "[écrire un module](../../dev/ecrire-un-module.md). Ne pas les charger en "
              "production." % ', '.join(code(name) for name in texts.EXAMPLE_MODULES)]
    return page('Paramètres des modules', *parts)


# ------------------------------------------------------------------------- variables

def page_environment():
    return page(
        "Variables d'environnement",
        "Variables lues par les daemons, leurs outils et le conteneur au démarrage. Pour les "
        "régler dans un déploiement, et pour celles du fichier `.env` (ports, limites), voir "
        "[configuration du déploiement](../../exploitation/02-configuration.md).",
        "Une variable à 0 ou 1 accepte aussi `true`, `yes`, `on`, `false`, `no` et `off`. Une "
        "autre valeur arrête le conteneur.",
        table(['Variable', 'Lue par', 'Défaut', 'Effet'],
              [(code(name), reader, default, text)
               for name, reader, default, text in texts.ENVIRONMENT]))


# ----------------------------------------------------------------- external commands

def command_arguments(name):
    """Return the arguments of a command, from the parameters of its method."""
    parameters = list(inspect.signature(getattr(ExternalCommandManager, name)).parameters)
    arguments = [parameter for parameter in parameters if parameter != 'self']
    try:
        return ';'.join(texts.ARGUMENTS[argument] for argument in arguments)
    except KeyError as exp:
        raise ReferenceError('%s: no text for the argument %s' % (name, exp)) from exp


def page_external_commands():
    commands = ExternalCommandManager.commands
    unsupported = sorted(name for name, entry in commands.items() if entry.get('unsupported'))
    without_method = sorted(name for name in commands if name not in unsupported
                            and not hasattr(ExternalCommandManager, name))
    if without_method:
        raise ReferenceError('no method for the commands %s' % ', '.join(without_method))
    described = {}
    for _, _, effects in texts.COMMANDS:
        described.update(effects)
    same_names('external commands', set(commands) - set(unsupported), described)

    sections = []
    for title, text, effects in texts.COMMANDS:
        sections += ['## %s' % title, text, table(['Commande', 'Arguments', 'Effet'], [
            (code(name), code(command_arguments(name)) if command_arguments(name) else '',
             effects[name]) for name in effects])]
    return page(
        'Commandes externes',
        "Une commande externe s'écrit `[<horodatage>] COMMANDE;argument;argument`. Elle arrive "
        "par Livestatus (`COMMAND [...]`), par le tube nommé `nagios.cmd` ou par Thruk : voir "
        "[checks passifs et commandes externes]"
        "(../15-checks-passifs-commandes-externes.md).",
        "Un nom d'hôte, de service ou de groupe s'écrit comme dans la configuration, majuscules "
        "comprises. Un `;` s'écrit `\\;`, sauf dans le dernier argument.",
        "Une commande refusée est écrite dans le journal du daemon qui la lit : « Unknown "
        "external command » (nom inconnu), « Malformed external command » (forme incorrecte), "
        "ou « is ignored: it has a missing argument, or the name of an unknown object ».",
        '## Arguments',
        table(['Argument', 'Valeur'],
              [(code_list(names), text) for names, text in texts.ARGUMENT_LEGEND]),
        *sections,
        '## Commandes Nagios non prises en charge',
        "Shinken les reconnaît, écrit « is not supported by Shinken, it does nothing » et ne fait "
        "rien : %s." % ', '.join(code(name) for name in unsupported),
        "Toute autre commande de Nagios est inconnue de Shinken.")


# ---------------------------------------------------------------------------- macros

def page_macros():
    # The macros of the lines "$NAME$=value" are read from a property of the same name
    config_macros = {name for name, source in Config.macros.items()
                     if not source.startswith('$')}
    empty = sorted(name for name in config_macros if not Config.macros[name])
    same_names('global macros', set(MacroResolver.macros) | config_macros - set(empty),
               texts.GLOBAL_MACROS)
    same_names('notification macros', Notification.macros, texts.NOTIFICATION_MACROS)

    sections = []
    for obj_type, title in (('host', "Macros de l'hôte"), ('service', 'Macros du service'),
                            ('contact', 'Macros du contact'),
                            ('hostgroup', "Macros d'un groupe d'hôtes"),
                            ('servicegroup', "Macros d'un groupe de services"),
                            ('contactgroup', "Macros d'un groupe de contacts"),
                            ('realm', "Macros d'un realm")):
        cls = Config.types_creations[obj_type][0]
        rows = []
        for name, source in sorted(cls.macros.items()):
            if source in texts.MACRO_SOURCES:
                rows.append((code('$%s$' % name), texts.MACRO_SOURCES[source]))
            elif source in cls.properties:
                rows.append((code('$%s$' % name), 'Directive %s.' % code(source)))
            else:
                raise ReferenceError('%s: no text for the source %s of the macro %s'
                                     % (obj_type, source, name))
        sections += ['## %s' % title, table(['Macro', 'Valeur'], rows)]

    def rows_of(described):
        return [(code('$%s$' % name), text) for name, text in described.items()]

    return page(
        'Macros',
        "Shinken remplace une macro `$NOM$` par sa valeur avant de lancer une commande. Voir "
        "[macros](../11-macros.md) pour l'usage. Une macro inconnue est remplacée par du vide.",
        "Les caractères de `illegal_macro_output_chars` "
        "([shinken.cfg](directives-shinken-cfg.md)) sont retirés des macros qui viennent d'un "
        "plugin ou d'un utilisateur : %s." % ', '.join(
            code('$%s$' % name) for name in sorted(MacroResolver.output_macros)),
        '## Macros particulières',
        table(['Macro', 'Valeur'], [
            ('`$ARG1$` … `$ARGn$`', "Arguments de la commande, écrits après `!` dans "
                                    "`check_command`."),
            ('`$USER1$` … `$USER256$`, `$NOM$`', "Macros de ressource, créées par une ligne "
                                                 "`$NOM$=valeur` (dossier `resource.d`)."),
            ('`$_HOSTNOM$`, `$_SERVICENOM$`, `$_CONTACTNOM$`',
             "Macro personnalisée `_NOM` de l'hôte, du service ou du contact."),
            ('`$HOSTSTATE:hôte$`, `$SERVICESTATE:hôte:service$`',
             "Macro d'un autre objet, dont le nom suit le `:`."),
        ]),
        '## Macros globales',
        table(['Macro', 'Valeur'], rows_of(texts.GLOBAL_MACROS)),
        "Toujours vides, gardées pour les commandes écrites pour Nagios : %s."
        % ', '.join(code('$%s$' % name) for name in empty),
        '## Macros de notification',
        "Elles n'existent que dans une commande de notification.",
        table(['Macro', 'Valeur'], rows_of(texts.NOTIFICATION_MACROS)),
        *sections)


# ----------------------------------------------------------------------------- pages

def page_index():
    lines = [HEADER, '# Référence de la configuration\n',
             "Pages générées depuis le code de cette version. Elles disent aussi ce que Shinken "
             "accepte sans s'en servir. Pour comprendre les notions, commencer par le "
             "[parcours administrateur](../README.md).\n",
             "| Où l'écrire | Page |", '|---|---|',
             "| `shinken.cfg` | [Directives de shinken.cfg](directives-shinken-cfg.md) |",
             "| `daemons/*.ini` | [Options des daemons](options-daemons-ini.md) |",
             "| `modules/*.cfg` | [Paramètres des modules](parametres-modules.md) |",
             "| environnement, `.env` | "
             "[Variables d'environnement](variables-environnement.md) |",
             "| lignes de commande des objets `command` | [Macros](macros.md) |",
             "| Livestatus, `nagios.cmd` | [Commandes externes](commandes-externes.md) |",
             '', '## Objets de configuration\n']
    for obj_type, title in texts.OBJECTS:
        lines.append('- [%s](objet-%s.md)' % (title, obj_type))
    lines += ['', "Les anciens noms `normal_check_interval`, `retry_check_interval`, `criticity` et "
              "`min_criticity` sont encore acceptés, à la place de `check_interval`, "
              "`retry_interval`, `business_impact` et `min_business_impact`. Dans `shinken.cfg`, "
              "`nagios_user`, `nagios_group` et `modulesdir` valent `shinken_user`, "
              "`shinken_group` et `modules_dir`."]
    lines += ['', 'Voir aussi le [glossaire](../../glossaire.md) et la [FAQ](../../faq.md).', '',
              'Régénérer ces pages après une modification du code : '
              '`python doc/tools/gen_reference.py`.']
    return '\n'.join(lines) + '\n'


def check_texts():
    """Refuse the texts that describe nothing."""
    names, typed = set(), set()
    for obj_type, _ in texts.OBJECTS:
        cls = Config.types_creations[obj_type][0]
        names |= set(documented(cls))
        typed |= {'%s:%s' % (name, obj_type) for name in documented(cls)}
    names.add('address0 … address31')
    for what in (texts.DESCRIPTIONS, texts.UNREAD_NOTES):
        unknown = sorted(name for name in what if name not in (typed if ':' in name else names))
        if unknown:
            raise ReferenceError('not a directive: %s' % ', '.join(unknown))


def build_pages():
    """Return the content of each page, by name of file."""
    check_texts()
    pages = {'README.md': page_index(),
             'directives-shinken-cfg.md': page_config(),
             'options-daemons-ini.md': page_ini(),
             'parametres-modules.md': page_modules(),
             'variables-environnement.md': page_environment(),
             'commandes-externes.md': page_external_commands(),
             'macros.md': page_macros()}
    for obj_type, title in texts.OBJECTS:
        cls = Config.types_creations[obj_type][0]
        pages['objet-%s.md' % obj_type] = page_object(obj_type, title, cls)
    return pages


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument('--check', action='store_true',
                        help='do not write, exit 1 if a generated page differs')
    args = parser.parse_args()
    try:
        pages = build_pages()
    except ReferenceError as exp:
        print('gen_reference.py: %s' % exp, file=sys.stderr)
        return 2
    # A page that this script wrote for an object that is gone
    stale = sorted(name for name in os.listdir(OUT_DIR)
                   if name.endswith('.md') and name not in pages)
    if not args.check:
        for name in stale:
            os.remove(os.path.join(OUT_DIR, name))
    for name, content in pages.items():
        path = os.path.join(OUT_DIR, name)
        current = None
        if os.path.exists(path):
            with open(path, encoding='utf-8') as handle:
                current = handle.read()
        if current == content:
            continue
        stale.append(name)
        if not args.check:
            with open(path, 'w', encoding='utf-8') as handle:
                handle.write(content)
    if args.check and stale:
        print('Stale reference pages: %s. Run python doc/tools/gen_reference.py.'
              % ', '.join(stale))
        return 1
    return 0


if __name__ == '__main__':
    sys.exit(main())
