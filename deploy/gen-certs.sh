#!/bin/sh
# Crée une autorité (CA) et le certificat des daemons, pour use_ssl=1.
#
# Usage : deploy/gen-certs.sh [-d DOSSIER] [NOM_OU_IP...]
#
#   -d DOSSIER    où écrire les fichiers (etc/certs du dépôt par défaut)
#   NOM_OU_IP     noms et adresses par lesquels les daemons se joignent, en plus
#                 des noms de la pile (arbiter, scheduler, poller, reactionner,
#                 broker, receiver) et de localhost
#
# Fichiers créés : ca.pem, server.cert et server.key, à copier sur chaque
# machine, et ca.key, à garder hors ligne : elle ne sert qu'à signer d'autres
# certificats. Un fichier déjà présent n'est jamais remplacé : pour ajouter un
# nom plus tard, supprimer server.cert et server.key puis relancer avec ca.key.
set -eu
# Une clé privée n'est jamais lisible par un autre utilisateur, même un instant
umask 077

cert_dir=$(dirname -- "$0")/../etc/certs
while getopts d:h option; do
  case "$option" in
    d) cert_dir=$OPTARG ;;
    *) sed -n '2,/^set -eu/{/^set/!s/^# \{0,1\}//p;}' "$0"; [ "$option" = h ]; exit ;;
  esac
done
shift $((OPTIND - 1))

fail() {
  echo "gen-certs.sh: $*" >&2
  exit 1
}

command -v openssl >/dev/null || fail "openssl est introuvable"
cd "$cert_dir" || fail "le dossier $cert_dir n'existe pas"
for file in server.key server.cert; do
  [ ! -e "$file" ] || fail "$PWD/$file existe déjà, rien n'est modifié"
done

names=""
for name in arbiter scheduler poller reactionner broker receiver localhost 127.0.0.1 "$@"; do
  case "$name" in
    *[!A-Za-z0-9.:*-]*|'') fail "nom ou adresse non valide : '$name'" ;;
    *:*) kind=IP ;;
    *[!0-9.]*) kind=DNS ;;
    *) kind=IP ;;
  esac
  names="${names:+$names,}$kind:$name"
done

work=$(mktemp -d ./.gen-certs.XXXXXX)
trap 'rm -rf "$work"' EXIT

# Courbe elliptique, ou RSA si cet openssl ne la connaît pas
new_key() {
  openssl genpkey -algorithm EC -pkeyopt ec_paramgen_curve:secp384r1 -out "$1" 2>/dev/null ||
    openssl genpkey -algorithm RSA -pkeyopt rsa_keygen_bits:3072 -out "$1"
}

# Les clients TLS stricts (Python 3.13 et suivants) exigent ces extensions
cat > "$work/openssl.cnf" <<CONFIG
[req]
distinguished_name = subject
prompt = no
[subject]
CN = Shinken
[authority]
basicConstraints = critical,CA:TRUE
keyUsage = critical,keyCertSign,cRLSign
subjectKeyIdentifier = hash
[server]
basicConstraints = critical,CA:FALSE
keyUsage = critical,digitalSignature,keyEncipherment
extendedKeyUsage = serverAuth
subjectKeyIdentifier = hash
authorityKeyIdentifier = keyid
subjectAltName = $names
CONFIG

if [ -e ca.pem ] && [ -e ca.key ]; then
  cp ca.pem ca.key "$work/"
elif [ -e ca.pem ] || [ -e ca.key ]; then
  fail "il faut ca.pem et ca.key pour signer avec l'autorité existante"
else
  new_key "$work/ca.key"
  openssl req -x509 -new -sha256 -days 3650 -config "$work/openssl.cnf" -extensions authority \
    -subj "/CN=Shinken CA" -key "$work/ca.key" -out "$work/ca.pem"
fi
new_key "$work/server.key"
openssl req -new -sha256 -config "$work/openssl.cnf" -subj "/CN=Shinken daemon" \
  -key "$work/server.key" -out "$work/server.csr"
openssl x509 -req -sha256 -days 1825 -in "$work/server.csr" \
  -CA "$work/ca.pem" -CAkey "$work/ca.key" -set_serial "0x$(openssl rand -hex 16)" \
  -extfile "$work/openssl.cnf" -extensions server -out "$work/server.cert" 2>/dev/null
openssl verify -CAfile "$work/ca.pem" "$work/server.cert" >/dev/null

# ln ne remplace jamais un fichier
[ -e ca.key ] || { ln "$work/ca.key" ca.key; ln "$work/ca.pem" ca.pem; }
ln "$work/server.key" server.key
ln "$work/server.cert" server.cert
chmod 644 ca.pem server.cert

echo "Certificats créés dans $PWD pour : $names"
echo "Clé du serveur : la donner à l'utilisateur des daemons, par exemple"
echo "  podman unshare chown 10001:10001 $PWD/server.key   (conteneurs sans root)"
echo "  chown shinken: $PWD/server.key                     (installation native)"
echo "Mettre ca.key à l'abri, hors de cette machine."
