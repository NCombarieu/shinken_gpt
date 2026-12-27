#!/bin/sh
# Point d'entrée de l'image Shinken.
#
# Usage : shinken-entrypoint <rôle> [options du daemon]
#   rôle : arbiter | scheduler | poller | reactionner | broker | receiver
#          check  (valide la configuration : shinken-arbiter -v, puis sort)
#          passive-ssh (réception des résultats passifs par SSH,
#                 doc/admin/recettes/passif-ssh.md)
#          shell  (ouvre un /bin/sh)   ou toute autre commande, exécutée telle quelle.
#   Les options vont au daemon. Sans « -c », il lit le fichier habituel de la
#   configuration : shinken.cfg ou daemons/<rôle>d.ini.
#
# La configuration montée (SHINKEN_CONFIG, /etc/shinken par défaut) n'est
# JAMAIS modifiée. Quand SHINKEN_CONTAINER_DNS=1 (cas de compose.yaml et des
# quadlets), elle est copiée dans SHINKEN_RUNTIME_CONFIG (/tmp/shinken-config)
# et la COPIE est adaptée au réseau des conteneurs :
#
#  1. address des satellites : dans chaque bloc « define scheduler|poller|
#     reactionner|broker|receiver » des fichiers *.cfg de la configuration,
#     une adresse locale (localhost, 127.0.0.1 ou ::1) est remplacée par le nom
#     DNS du conteneur : le rôle pour les daemons « <rôle>-master » (scheduler,
#     poller, ...), sinon le nom du daemon lui-même (poller_name poller-2 ->
#     address poller-2 : nommez le service compose comme le daemon).
#     Une adresse explicite (nom ou IP) n'est jamais touchée.
#  2. modules_dir des fichiers *.cfg et *.ini est forcé à SHINKEN_MODULES_DIR
#     (/usr/local/lib/shinken/modules), où l'image installe les modules.
#  3. si SHINKEN_STATUS_WEBUI=1 : modules/status-webui.cfg est créé si ce
#     module n'est pas défini (port 8080), et status-webui est ajouté
#     aux « modules » des brokers à l'adresse locale, et de celui de
#     brokers/broker-master.cfg.
#  4. modules livestatus et status_webui : « host » local (localhost, 127.0.0.1
#     ou ::1) devient SHINKEN_LIVESTATUS_HOST ou SHINKEN_STATUS_WEBUI_HOST
#     (0.0.0.0 par défaut), sinon le port publié ne répondrait pas. Pour garder
#     l'adresse locale, dans un pod par exemple : SHINKEN_LIVESTATUS_HOST=127.0.0.1
#     dans le conteneur de l'arbiter, car c'est lui qui envoie au broker la
#     configuration de ses modules. Une autre adresse n'est pas touchée.
#
# La copie contient le fichier désigné par un lien, pas le lien. Un fichier que le
# compte des daemons ne peut pas lire y reste un lien vers l'original : un message
# le nomme, et seul un daemon qui en a besoin s'arrête. certs/ca.key n'est pas
# copié : aucun daemon n'en a besoin.
#
# Secret partagé : les daemons ne répondent qu'aux requêtes qui le portent.
# Si rien n'est fourni (variable SHINKEN_SHARED_SECRET_FILE, ou fichier
# shared_secret dans la configuration montée), le premier conteneur démarré le
# crée dans le volume commun /var/lib/shinken ; les autres le réutilisent.
#
# SHINKEN_CONTAINER_DNS et SHINKEN_STATUS_WEBUI acceptent 1, true, yes, on et 0,
# false, no, off. Une autre valeur arrête le conteneur avec un message.
#
# Pour voir exactement ce qui tourne :
#   podman exec <conteneur> diff -ru /etc/shinken /tmp/shinken-config
set -eu

role="${1:-arbiter}"
[ "$#" -gt 0 ] && shift
config_root="${SHINKEN_CONFIG:-/etc/shinken}"
# passive/authorized_keys is read from the mounted configuration, never from the
# runtime copy (config_root points to the copy once it is prepared).
secrets_root="$config_root"

# Répertoire de données commun aux six conteneurs
data_root="${SHINKEN_DATA_DIR:-/var/lib/shinken}"

fail() {
  echo "shinken-entrypoint: $1" >&2
  exit "${2:-2}"
}

cannot_read() {
  echo "the user $(id -u):$(id -g) cannot read $1, chown or chmod it"
}

enabled() {
  # $1 = name of the variable, $2 = its value
  case "$(printf '%s' "$2" | tr '[:upper:]' '[:lower:]')" in
    1|true|yes|on) return 0 ;;
    ''|0|false|no|off) return 1 ;;
    *) fail "invalid value $1=$2, use 1 or 0" ;;
  esac
}

# File that the daemon reads when the command line gives none
case "$role" in
  arbiter|check) default_config=shinken.cfg ;;
  scheduler|broker|poller|reactionner|receiver) default_config="daemons/${role}d.ini" ;;
  shell|passive-ssh) default_config='' ;;
  *)
    default_config=''
    command -v "$role" >/dev/null || fail "unknown role or command '${role}'. Roles: \
arbiter scheduler poller reactionner broker receiver check passive-ssh shell" 127
    ;;
esac
for arg in "$@"; do
  case "$arg" in
    -c*|--config|--config=*|-h|--help|--version) default_config='' ;;
  esac
done
if [ -n "$default_config" ] && [ ! -f "${config_root}/${default_config}" ]; then
  [ ! -d "$config_root" ] || [ -x "$config_root" ] || fail "$(cannot_read "$config_root")"
  fail "${default_config} not found in ${config_root}: mount your configuration there"
fi

provide_shared_secret() {
  [ -z "${SHINKEN_SHARED_SECRET_FILE:-}" ] || return 0
  if [ -e "${config_root}/shared_secret" ]; then
    SHINKEN_SHARED_SECRET_FILE="${config_root}/shared_secret"
  elif [ "$role" = check ] && [ ! -e "${data_root}/shared_secret" ]; then
    # The first daemon started will create it. Without this file, the check would ask
    # the administrator to do it
    SHINKEN_SHARED_SECRET_FILE=$(mktemp)
    echo only-for-the-check >"$SHINKEN_SHARED_SECRET_FILE"
  else
    SHINKEN_SHARED_SECRET_FILE="${data_root}/shared_secret"
    # Création atomique : les conteneurs qui démarrent ensemble gardent le même
    shinken-secret create --file "$SHINKEN_SHARED_SECRET_FILE" >/dev/null
  fi
  export SHINKEN_SHARED_SECRET_FILE
}

defining() {
  # Files of the copy that define an object of the types $1 (a|b|c)
  grep -rlE --include='*.cfg' "^[[:space:]]*define[[:space:]]+($1)([^[:alnum:]_]|\$)" \
    "$runtime_root" || true
}

edit() {
  # $1 = file of the copy, rewritten in place; the rest = arguments of awk
  file="$1"
  shift
  awk "$@" "$file" >"$file.tmp"
  mv "$file.tmp" "$file"
}

# Common to the awk scripts below. Files written on Windows (CRLF) are accepted.
awk_library='
  function value_of(line) {
    sub(/^[[:space:]]*[^[:space:]]+[[:space:]]*/, "", line)
    sub(/[[:space:];].*$/, "", line)
    return line
  }
  function is_local(value) {
    value = tolower(value)
    return value == "localhost" || value == "127.0.0.1" || value == "::1"
  }
  function replace_value(line, value) {
    match(line, /^[[:space:]]*[^[:space:]]+[[:space:]]+/)
    return substr(line, 1, RLENGTH) value substr(line, RLENGTH + 1 + length(value_of(line)))
  }
  { sub(/\r$/, "") }
'

rewrite_satellites() {
  # $1 = .cfg file, $2 = 1 to give the status-webui module to the brokers
  edit "$1" -v webui="$2" "$awk_library"'
    function add_webui(line,   list) {
      match(line, /^[^;]*[^;[:space:]]/)
      list = substr(line, 1, RLENGTH)
      if (list ~ /[[:space:],]status-webui([[:space:],]|$)/) return line
      return list (list ~ /^[[:space:]]*modules$/ ? "    " : ",") "status-webui" \
        substr(line, RLENGTH + 1)
    }
    function flush(   i, words, target, here, listed) {
      target = (name == kind "-master") ? kind : name
      here = FILENAME ~ /\/brokers\/broker-master\.cfg$/
      for (i = 1; i <= n; i++) {
        split(buf[i], words)
        if (words[1] == "address" && is_local(value_of(buf[i]))) {
          here = 1
          if (target != "") buf[i] = replace_value(buf[i], target)
        }
      }
      for (i = 1; i <= n; i++) {
        split(buf[i], words)
        if (webui && here && kind == "broker") {
          if (words[1] == "modules") {
            buf[i] = add_webui(buf[i])
            listed = 1
          } else if (!listed && buf[i] ~ /^[[:space:]]*\}/) {
            print "    modules    status-webui"
          }
        }
        print buf[i]
      }
      n = 0; kind = ""; name = ""; inblock = 0
    }
    /^[[:space:]]*define[[:space:]]+(scheduler|poller|reactionner|broker|receiver)([^[:alnum:]_]|$)/ {
      if (inblock) flush()
      inblock = 1
      kind = $2; sub(/\{.*/, "", kind)
    }
    inblock {
      buf[++n] = $0
      if ($1 == kind "_name") name = value_of($0)
      if ($0 ~ /^[[:space:]]*\}/) flush()
      next
    }
    { print }
    END { if (inblock) flush() }
  '
}

rewrite_listen_address() {
  # $1 = .cfg file: replace a local listen address of the modules reached from outside
  edit "$1" -v livestatus="${SHINKEN_LIVESTATUS_HOST:-0.0.0.0}" \
    -v status_webui="${SHINKEN_STATUS_WEBUI_HOST:-0.0.0.0}" "$awk_library"'
    function flush(   i, words) {
      for (i = 1; i <= n; i++) {
        split(buf[i], words)
        if (address != "" && words[1] == "host" && is_local(value_of(buf[i]))) {
          buf[i] = replace_value(buf[i], address)
        }
        print buf[i]
      }
      n = 0; address = ""
    }
    /^[[:space:]]*define[[:space:]]/ { flush() }
    {
      buf[++n] = $0
      if ($1 == "module_type" && value_of($0) == "livestatus") address = livestatus
      if ($1 == "module_type" && value_of($0) == "status_webui") address = status_webui
      if ($0 ~ /^[[:space:]]*\}/) flush()
    }
    END { flush() }
  '
}

copy_config() {
  # The daemons follow the links: so does the copy, to adapt these files too. What
  # cannot be read stays a link: only a daemon that needs it stops, with its name.
  [ -r "$config_root" ] && [ -x "$config_root" ] || fail "$(cannot_read "$config_root")"
  closed=$(mktemp)
  (
    cd "$config_root"
    find -L . -path ./certs/ca.key -o \
      \( -type l -o ! -readable -o -type d ! -executable \) -prune -fprint "$closed" -o \
      \( -type d -o -type f \) -print0 |
      tar -c --null --no-recursion -h -T - -f - |
      tar -x -m --no-same-owner --no-same-permissions -C "$runtime_root" -f -
  )
  # The directories mounted in the container may be read-only
  chmod -R u+w "$runtime_root"
  while IFS= read -r name; do
    name="${name#./}"
    if [ -e "${config_root}/${name}" ]; then
      echo "shinken-entrypoint: WARNING: $(cannot_read "${config_root}/${name}")" \
        "if a daemon needs it" >&2
    fi
    if [ -d "${config_root}/${name}" ]; then
      # Shinken would only warn, and start without the hosts that it may hold
      mkdir "${runtime_root}/${name}"
      name="${name}/unreadable-directory.cfg"
    fi
    ln -s "${config_root}/${name}" "${runtime_root}/${name}"
  done <"$closed"
  rm "$closed"
}

prepare_container_config() {
  webui=0
  if enabled SHINKEN_STATUS_WEBUI "${SHINKEN_STATUS_WEBUI:-}"; then webui=1; fi
  if ! enabled SHINKEN_CONTAINER_DNS "${SHINKEN_CONTAINER_DNS:-}"; then return 0; fi

  runtime_root="${SHINKEN_RUNTIME_CONFIG:-/tmp/shinken-config}"
  rm -rf "$runtime_root"
  mkdir -p "$runtime_root"
  copy_config

  # 1. Adresses des satellites, et module status-webui des brokers
  defining 'scheduler|poller|reactionner|broker|receiver' | while IFS= read -r cfg; do
    rewrite_satellites "$cfg" "$webui"
  done

  # 2. modules_dir (caractères spéciaux de sed protégés)
  modules_dir=$(printf '%s' "${SHINKEN_MODULES_DIR:-/usr/local/lib/shinken/modules}" \
    | sed 's/[\\&#]/\\&/g')
  { grep -rlE --include='*.cfg' --include='*.ini' '^[[:space:]]*modules_dir[[:space:]]*=' \
    "$runtime_root" || true; } | while IFS= read -r file; do
    sed -i -E "s#^([[:space:]]*modules_dir[[:space:]]*=).*#\1${modules_dir}#" "$file"
  done

  # 3. Mini interface web de statut du broker
  if [ "$webui" = 1 ] && ! grep -rqsE --include='*.cfg' \
      '^[[:space:]]*module_name[[:space:]]+status-webui' "$runtime_root"; then
    mkdir -p "$runtime_root/modules"
    cat >"$runtime_root/modules/status-webui.cfg" <<'EOF'
define module {
    module_name     status-webui
    module_type     status_webui
    host            127.0.0.1
    port            8080
}
EOF
  fi

  # 4. Adresses d'écoute de Livestatus et de la mini interface web
  defining module | while IFS= read -r cfg; do
    rewrite_listen_address "$cfg"
  done

  config_root="$runtime_root"
}

run_passive_sshd() {
  # Fixed paths and port: compose.yaml and the quadlet publish 2222, and mount
  # passive/authorized_keys with the configuration.
  state_dir="${data_root}/passive-ssh"
  runtime=/tmp/shinken-sshd
  authorized="${secrets_root}/passive/authorized_keys"
  port=2222
  livestatus="${SHINKEN_PASSIVE_LIVESTATUS:-broker:50000}"
  case "$livestatus" in
    *[!A-Za-z0-9.:_-]*|"") fail "invalid SHINKEN_PASSIVE_LIVESTATUS=$livestatus (expected host:port)" 1 ;;
  esac
  mkdir -p "$state_dir" "$runtime"
  chmod 700 "$state_dir" "$runtime"
  [ -f "$state_dir/ssh_host_ed25519_key" ] \
    || ssh-keygen -q -t ed25519 -N "" -f "$state_dir/ssh_host_ed25519_key"
  if [ ! -r "$authorized" ]; then
    fail "$authorized is missing or unreadable; no client could connect" 1
  fi
  # sshd (StrictModes) checks the ownership and modes of AuthorizedKeysFile
  # and of every parent directory: use a private copy outside /tmp.
  cp "$authorized" "$state_dir/authorized_keys"
  chmod 600 "$state_dir/authorized_keys"
  cat >"$runtime/sshd_config" <<EOF
Port $port
HostKey $state_dir/ssh_host_ed25519_key
PidFile $runtime/sshd.pid
AuthorizedKeysFile $state_dir/authorized_keys
AllowUsers $(id -un)
PubkeyAuthentication yes
PasswordAuthentication no
KbdInteractiveAuthentication no
UsePAM no
PermitUserEnvironment no
PermitUserRC no
ExposeAuthInfo yes
ForceCommand /usr/local/bin/shinken-passive-receive --livestatus $livestatus --authorized-keys $state_dir/authorized_keys
DisableForwarding yes
PermitTTY no
PrintMotd no
LogLevel INFO
EOF
  exec /usr/sbin/sshd -D -e -f "$runtime/sshd_config"
}

case "$role" in
  arbiter|scheduler|broker|poller|reactionner|receiver)
    # The daemons would work and be healthy, but save nothing
    if [ -d "$data_root" ] && [ ! -w "$data_root" ]; then
      echo "shinken-entrypoint: WARNING: the user $(id -u):$(id -g) cannot write in" \
        "${data_root}, chown it: the states and the history will be lost" >&2
    fi
    ;;
esac
case "$role" in
  arbiter|scheduler|broker|poller|reactionner|receiver|check) provide_shared_secret ;;
esac
prepare_container_config

# Sans cela, la mémoire du scheduler grossit à chaque rechargement : la bibliothèque C garde
# de la mémoire libre pour chaque thread
if [ "$role" = scheduler ]; then
  export MALLOC_ARENA_MAX="${MALLOC_ARENA_MAX:-2}"
fi

if [ -n "$default_config" ]; then
  set -- -c "${config_root}/${default_config}" "$@"
fi
case "$role" in
  arbiter|scheduler|broker|poller|reactionner|receiver)
    exec "shinken-${role}" "$@"
    ;;
  check)
    exec shinken-arbiter -v "$@"
    ;;
  passive-ssh)
    run_passive_sshd
    ;;
  shell)
    exec /bin/sh "$@"
    ;;
  *)
    exec "$role" "$@"
    ;;
esac
