# Image Shinken (Python 3) : un seul image pour les six daemons, le rôle est
# passé en argument (voir containers/entrypoint.sh).
#
#   podman build --format docker -t localhost/shinken:2.4.3 -t localhost/shinken:latest \
#       --build-arg VCS_REF=$(git rev-parse --short HEAD) \
#       --build-arg SOURCE_DATE_EPOCH=$(git log -1 --format=%ct) .
#
# --format docker est nécessaire : le format OCI par défaut de Podman ignore
# HEALTHCHECK (avertissement « HEALTHCHECK is not supported for OCI image format »).
#
# Même code Python à chaque construction : image de base donnée par son digest,
# dépendances et outils par requirements.lock et requirements-build.lock (version
# et sha256), dates de la wheel par SOURCE_DATE_EPOCH. Les paquets Debian ne sont
# pas figés : ils reçoivent les correctifs de sécurité du jour de la construction.
#
# Base Debian 13 : python:3.13-slim-trixie du 2026-12-23. Pour la mettre à jour :
#   podman pull docker.io/library/python:3.13-slim-trixie
#   podman image inspect --format '{{.Digest}}' docker.io/library/python:3.13-slim-trixie
ARG PYTHON_IMAGE=docker.io/library/python@sha256:608ead88b4be5e5f73e861b3fc7cc07076c9565a907051140a252e4d7be36534

# The digest is in ARG PYTHON_IMAGE above (hadolint cannot resolve it).
# hadolint ignore=DL3006
FROM ${PYTHON_IMAGE} AS builder

ENV PIP_DISABLE_PIP_VERSION_CHECK=1 \
    PIP_NO_CACHE_DIR=1

# Compilateur et en-têtes uniquement pour le cas où pip ne trouve pas de
# wheel binaire de pycurl pour l'architecture.
# Les versions apt suivent la base Debian épinglée (pas de pin par paquet).
# hadolint ignore=DL3008
RUN apt-get update \
    && apt-get install -y --no-install-recommends build-essential libcurl4-openssl-dev libssl-dev \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /src
COPY requirements.lock requirements-build.lock ./
# Toutes les dépendances sont construites ici en wheels : l'étape finale
# installe hors ligne (--no-index) et n'a pas besoin de compilateur. Sans
# isolation, une construction ne télécharge rien d'autre que les fichiers .lock.
RUN python -m pip install --require-hashes -r requirements-build.lock \
    && python -m pip wheel --require-hashes --no-build-isolation \
        --wheel-dir /dist -r requirements.lock

COPY pyproject.toml setup.py setup.cfg MANIFEST.in README.rst COPYING ./
COPY shinken/ shinken/
COPY bin/ bin/
# Même wheel à chaque construction : ses fichiers portent la date du commit si
# elle est donnée, sinon le 1er janvier 1980, et leurs droits ne dépendent pas de
# l'umask de la machine.
ARG SOURCE_DATE_EPOCH=315532800
RUN chmod -R go=rX . \
    && SOURCE_DATE_EPOCH="${SOURCE_DATE_EPOCH}" \
        python -m build --wheel --no-isolation --outdir /dist


# The digest is in ARG PYTHON_IMAGE above (hadolint cannot resolve it).
# hadolint ignore=DL3006
FROM ${PYTHON_IMAGE} AS runtime

ARG SHINKEN_VERSION=2.4.3
ARG VCS_REF=unknown
ARG BUILD_DATE=unknown

LABEL org.opencontainers.image.title="Shinken" \
      org.opencontainers.image.description="Shinken monitoring daemons (Python 3): arbiter, scheduler, poller, reactionner, broker, receiver" \
      org.opencontainers.image.version="${SHINKEN_VERSION}" \
      org.opencontainers.image.revision="${VCS_REF}" \
      org.opencontainers.image.created="${BUILD_DATE}" \
      org.opencontainers.image.licenses="AGPL-3.0-or-later" \
      org.opencontainers.image.source="https://github.com/NCombarieu/shinken_gpt" \
      org.opencontainers.image.documentation="https://github.com/NCombarieu/shinken_gpt/tree/modernize/podman-python3/doc"

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    PIP_NO_CACHE_DIR=1 \
    SHINKEN_CONFIG=/etc/shinken \
    SHINKEN_MODULES_DIR=/usr/local/lib/shinken/modules

# Outils d'exploitation et plugins de supervision :
# - monitoring-plugins-basic/-standard : check_ping, check_icmp, check_http,
#   check_tcp, check_disk, check_dig, check_snmp, check_ldap, ... ($NAGIOSPLUGINSDIR$)
# - nagios-nrpe-plugin : check_nrpe ; openssh-client : check_by_ssh
# - nagios-snmp-plugins + libnet-snmp-perl + perl : check_snmp_*.pl (manubulon) ;
#   libcrypt-des-perl, libcrypt-rijndael-perl, libdigest-hmac-perl : SNMPv3
#   (authentification et chiffrement) pour ces plugins
# - openssh-server : récepteur des résultats passifs envoyés par SSH (rôle
#   passive-ssh, doc/admin/recettes/passif-ssh.md) ; aucune clé d'hôte n'est
#   gardée dans l'image, le rôle génère la sienne au premier démarrage
# - snmp, bind9-dnsutils, iputils-ping : snmpget, dig, ping utilisés par les plugins
# - libmariadb3, libpq5 : bibliothèques de check_mysql / check_pgsql (seulement
#   « recommandées » par monitoring-plugins-standard, donc pas installées sinon)
# - procps (pkill/ps), tzdata (variable TZ), ca-certificates (TLS SMTP/HTTP)
# - libcurl4t64 : pycurl si la wheel a été compilée localement
# - tini : PID 1, récupère les processus zombies
# hadolint ignore=DL3008
RUN apt-get update \
    && apt-get install -y --no-install-recommends \
        bind9-dnsutils \
        ca-certificates \
        iputils-ping \
        libcrypt-des-perl \
        libcrypt-rijndael-perl \
        libcurl4t64 \
        libdigest-hmac-perl \
        libmariadb3 \
        libnet-snmp-perl \
        libpq5 \
        monitoring-plugins-basic \
        monitoring-plugins-standard \
        nagios-nrpe-plugin \
        nagios-snmp-plugins \
        openssh-client \
        openssh-server \
        perl \
        procps \
        snmp \
        tini \
        tzdata \
    && rm -rf /var/lib/apt/lists/* \
    && rm -f /etc/ssh/ssh_host_*_key /etc/ssh/ssh_host_*_key.pub \
    && groupadd --gid 10001 shinken \
    && useradd --uid 10001 --gid shinken --home-dir /var/lib/shinken --no-create-home \
        --shell /bin/sh shinken \
    && install -d -o shinken -g shinken -m 0750 /etc/shinken /var/lib/shinken /var/log/shinken /run/shinken \
    && install -d -m 0755 /usr/local/lib/shinken /usr/local/lib/shinken/plugins-local

# Installation hors ligne des wheels construites ci-dessus (versions figées).
# « livestatus » ajoute regex, qui borne la durée des recherches de Livestatus.
# L'image de base n'a pas les fichiers .pyc de Python. Sans eux, chaque commande
# recompile ce qu'elle importe : le test de santé, toutes les 30 secondes dans six
# conteneurs, coûte trois fois plus de processeur.
# hadolint ignore=DL3013
RUN --mount=type=bind,from=builder,source=/dist,target=/tmp/dist \
    python -m pip install --no-index --find-links /tmp/dist "shinken[livestatus]" \
    && python -m compileall -q "$(python -c 'import argparse, os; print(os.path.dirname(argparse.__file__))')"

# Code en lecture seule pour l'utilisateur shinken (propriétaire root).
# - modules/ : modules des daemons (SHINKEN_MODULES_DIR, modules_dir des .ini)
# - libexec/ : scripts fournis par Shinken ($PLUGINSDIR$), dont notify_by_email.py
# - cli/     : commandes de l'outil « shinken »
# La configuration (etc/) n'est PAS copiée : elle est montée sur /etc/shinken.
COPY modules/ /usr/local/lib/shinken/modules/
COPY libexec/ /usr/local/lib/shinken/libexec/
COPY cli/ /usr/local/lib/shinken/cli/
COPY --chmod=0755 containers/entrypoint.sh /usr/local/bin/shinken-entrypoint
COPY --chmod=0755 containers/shinken-passive-receive /usr/local/bin/shinken-passive-receive

USER 10001:10001
WORKDIR /var/lib/shinken
VOLUME ["/var/lib/shinken", "/var/log/shinken"]

# Vérifie que le daemon répond réellement sur son port (GET /ping) ; le rôle
# est déduit de la ligne de commande du conteneur.
HEALTHCHECK --interval=30s --timeout=10s --start-period=60s --retries=3 \
    CMD ["shinken-healthcheck", "--daemon", "auto", "--timeout", "5"]

ENTRYPOINT ["/usr/bin/tini", "--", "/usr/local/bin/shinken-entrypoint"]
CMD ["arbiter"]
