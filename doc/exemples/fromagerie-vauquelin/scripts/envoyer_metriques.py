#!/usr/bin/env python3
"""Envoie les mesures d'un résultat à Graphite, en texte (port 2003).

    envoyer_metriques.py SERVEUR:PORT DATE HOTE SERVICE PERFDATA

Une ligne par mesure : shinken.srv-web-01.HTTPS.time 0.12 1799000000
"""
import re
import socket
import sys

serveur, date, hote, service, perfdata = sys.argv[1:]


def nom(texte):
    """Graphite sépare avec des points et des espaces."""
    return re.sub(r"[^\w-]+", "_", texte).strip("_") or "_"


# « C: used=5,2B;1;2 vide=U » : Shinken retire les apostrophes, donc un nom peut contenir des
# espaces. Ce qui n'est pas un nombre, comme U (pas de valeur), n'est pas envoyé.
NOMBRE = re.compile(r"[-+]?(\d+([.,]\d*)?|[.,]\d+)([eE][-+]?\d+)?")
mesures = [(cle, NOMBRE.match(valeur)) for cle, valeur in re.findall(r"([^=]+)=(\S+)", perfdata)]
lignes = [f"shinken.{nom(hote)}.{nom(service)}.{nom(cle)} {valeur[0].replace(',', '.')} {date}\n"
          for cle, valeur in mesures if valeur]
if lignes:
    adresse, port = serveur.rsplit(":", 1)
    with socket.create_connection((adresse, int(port)), timeout=4) as connexion:
        connexion.sendall("".join(lignes).encode())
