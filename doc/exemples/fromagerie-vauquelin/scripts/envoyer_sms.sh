#!/bin/sh
# Dépose un SMS pour smsd (paquet « smstools »), qui pilote le modem de cette machine.
#   envoyer_sms.sh NUMERO TEXTE
# Le compte shinken doit pouvoir écrire dans $SMS_SPOOL (groupe « smsd »).
set -eu

spool=${SMS_SPOOL:-/var/spool/sms/outgoing}
numero=${1#+}
texte=$2

case $numero in
  ''|*[!0-9]*) echo "numéro incorrect : $1" >&2; exit 1 ;;
esac

# smsd ignore un fichier .LOCK : il ne lit jamais un message à moitié écrit
fichier=$(mktemp "$spool/shinken.XXXXXX.LOCK")
printf 'To: %s\n\n%s\n' "$numero" "$(printf %s "$texte" | cut -c1-160)" >"$fichier"
chmod 660 "$fichier"
mv "$fichier" "${fichier%.LOCK}"
