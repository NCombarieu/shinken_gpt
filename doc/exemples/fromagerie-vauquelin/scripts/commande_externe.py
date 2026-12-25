#!/usr/bin/env python3
"""Envoie une commande externe à un Livestatus.

    commande_externe.py [--serveur ADRESSE:PORT] COMMANDE [ARGUMENT...]

Un argument « @+7200 » devient la date de maintenant, plus 7200 secondes. Exemples :
    commande_externe.py SCHEDULE_HOSTGROUP_SVC_DOWNTIME frontaux @+0 @+7200 1 0 0 \\
        exploitation 'Mise à jour'
    commande_externe.py PROCESS_SERVICE_CHECK_RESULT srv-bdd-01 'Sauvegarde nocturne' 0 OK
Livestatus ne répond rien : c'est le journal de son broker qui dit si une commande est refusée.
"""
import re
import socket
import sys
import time

arguments = sys.argv[1:]
serveur = "127.0.0.1:50000"
if arguments[:1] == ["--serveur"]:
    serveur, arguments = arguments[1], arguments[2:]
if not arguments:
    sys.exit(__doc__)
maintenant = int(time.time())
# Un saut de ligne terminerait la commande, et la suite serait lue comme une autre
champs = [" ".join(argument.splitlines()) for argument in arguments]
champs = [re.sub(r"^@\+(\d+)$", lambda m: str(maintenant + int(m[1])), champ)
          for champ in champs]
adresse, port = serveur.rsplit(":", 1)
with socket.create_connection((adresse, int(port)), timeout=10) as connexion:
    connexion.sendall(f"COMMAND [{maintenant}] {';'.join(champs)}\n\n".encode())
    connexion.shutdown(socket.SHUT_WR)
    connexion.recv(1)  # attend que le serveur ferme : il a lu la commande
