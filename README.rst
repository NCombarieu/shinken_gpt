=======
Shinken
=======

Moteur de supervision compatible Nagios, porté en **Python 3**. Il s'installe
par **conteneurs Podman**, ou par **paquets deb et rpm**.

Cette version reprend `Shinken <https://github.com/naparuba/shinken>`_ 2.4,
dont le développement s'est arrêté en Python 2. Elle conserve le format de
configuration (``define host { ... }``, modèles, macros, ``$USER1$``,
business rules, realms), les plugins Nagios, les commandes externes et
l'interface Livestatus utilisée par Thruk.

Fonctionnalités
===============

- Six daemons spécialisés (arbiter, scheduler, poller, reactionner, broker,
  receiver), distribuables sur plusieurs machines.
- Plugins standard (monitoring-plugins, NRPE, SNMP) et scripts maison
  déposés dans ``plugins-local/``.
- Notifications par e-mail via un relais SMTP.
- Livestatus avec historique SQLite, pour Thruk et les outils compatibles.
- Rétention de l'état (acquittements, downtimes) entre les redémarrages,
  y compris la reprise d'un fichier de Shinken 2.4.
- Tube ``nagios.cmd`` pour les commandes externes.
- Reprise par des daemons de secours (arbiter, scheduler, et les autres).
- Échanges entre daemons protégés par un secret partagé, TLS en option.
- Image conteneur versionnée, quadlets systemd, paquets, tests de santé.

Démarrage rapide
================

Prérequis : Linux, Podman 4.7 ou plus, ``podman-compose``, ``git``.

.. code-block:: bash

  git clone <url-du-depot> shinken
  cd shinken
  cp .env.example .env                       # fuseau horaire, version, ports
  # adapter etc/contacts/admin.cfg et etc/resource.d/notifications.cfg
  BUILDAH_FORMAT=docker podman-compose build
  podman run --rm -v ./etc:/etc/shinken:ro,z -e SHINKEN_CONTAINER_DNS=1 \
      localhost/shinken:2.4.3 check
  podman-compose up -d
  podman-compose exec broker shinken-healthcheck

La page d'état est servie sur ``http://127.0.0.1:8081/`` et Livestatus sur
``127.0.0.1:50000``. Le secret partagé des daemons est créé tout seul au premier
démarrage. Détails : `installation <doc/exploitation/01-installation.md>`_.

Sans conteneur : construisez et installez les paquets avec
`packaging/README.md <packaging/README.md>`_.

Documentation
=============

Toute la documentation est en français dans `doc/ <doc/README.md>`_ :

- `administrateur de la supervision <doc/admin/README.md>`_ : configuration,
  plugins, recettes, du niveau simple au niveau expert ;
- `exploitant système <doc/exploitation/README.md>`_ : installation,
  sauvegarde, mise à jour, sécurité, dépannage ;
- `migration depuis Shinken 2.4 <doc/migration-depuis-shinken-master.md>`_ ;
- `développeur <doc/dev/README.md>`_ et `DEVELOPMENT.md <DEVELOPMENT.md>`_ ;
- `état des lieux <doc/revue/06-etat-des-lieux.md>`_ : ce qui a été corrigé,
  comment c'est prouvé, ce qui reste.

Statut du projet
================

- **Aucune version n'est encore publiée.** Le code annonce ``2.4.3``, qui est
  aussi le numéro d'une version de 2016 du projet d'origine. Les étiquettes git
  ``2.4*`` désignent ce projet, en Python 2 : ne les installez pas. Désignez
  l'état installé par son commit.
- Python 3.11 à 3.14. Avant une mise à jour, lisez le début du
  `Changelog <Changelog>`_.
- Le remplacement d'une installation Shinken 2.4 se fait en une seule
  bascule (les daemons des deux versions ne communiquent pas) ; plusieurs
  modules tiers de Shinken 2.4 (``webui``, ``graphite``, ``mongodb``…) ne
  sont pas disponibles. Voir le `guide de migration
  <doc/migration-depuis-shinken-master.md>`_.
- Livestatus n'a pas d'authentification, et sans TLS les échanges entre
  daemons passent en clair : gardez-les sur un réseau privé (voir `sécurité
  <doc/exploitation/09-securite.md>`_).
- Essayé avec un vrai Thruk et entre deux machines virtuelles, pas encore sur un vrai
  parc. Voir l'`état des lieux <doc/revue/06-etat-des-lieux.md>`_.

Contribuer
==========

Voir `CONTRIBUTING.rst <CONTRIBUTING.rst>`_. Les anomalies propres à cette
version (Python 3, conteneurs) sont à signaler sur ce dépôt et non sur le
projet d'origine.

Licence
=======

GNU Affero General Public License v3 ou ultérieure (voir ``COPYING``).
