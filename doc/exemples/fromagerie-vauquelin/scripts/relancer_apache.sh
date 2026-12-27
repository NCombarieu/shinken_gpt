#!/bin/sh
# Relance Apache sur le serveur en panne, une seule fois : au 2e échec, avant d'appeler
# quelqu'un (3e échec).
#   relancer_apache.sh ETAT TYPE TENTATIVE COMPTE@ADRESSE CLE_SSH
# Sur le serveur, authorized_keys n'autorise que cette action :
#   command="sudo systemctl restart apache2",restrict ssh-ed25519 AAAA... supervision
set -eu

[ "$1/$2/$3" = "CRITICAL/SOFT/2" ] || exit 0

exec ssh -i "$5" -o BatchMode=yes -o ConnectTimeout=10 \
    -o StrictHostKeyChecking=accept-new "$4" relancer-apache
