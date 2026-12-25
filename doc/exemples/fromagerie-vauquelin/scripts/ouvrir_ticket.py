#!/usr/bin/env python3
"""Envoie une notification à l'outil de tickets, en JSON.

    ouvrir_ticket.py URL FICHIER_DU_JETON

Les macros arrivent dans les variables NAGIOS_* (enable_environment_macros 1). « cle » est la
même pour la panne, ses rappels et son retour : l'outil ouvre un seul ticket, et le ferme.
"""
import json
import os
import sys
import urllib.request

url, fichier_du_jeton = sys.argv[1:]
macro = {nom: os.environ.get("NAGIOS_" + nom, "") for nom in (
    "NOTIFICATIONTYPE", "HOSTNAME", "HOSTALIAS", "HOSTSTATE", "HOSTOUTPUT", "SERVICEDESC",
    "SERVICESTATE", "SERVICEOUTPUT", "LONGDATETIME", "_CONTACTFILE_ATTENTE")}
quoi = "SERVICE" if macro["SERVICEDESC"] else "HOST"
ticket = {
    "cle": "/".join(filter(None, (macro["HOSTNAME"], macro["SERVICEDESC"]))),
    "type": macro["NOTIFICATIONTYPE"],
    "file": macro["_CONTACTFILE_ATTENTE"],
    "machine": macro["HOSTALIAS"],
    "etat": macro[quoi + "STATE"],
    "texte": macro[quoi + "OUTPUT"],
    "date": macro["LONGDATETIME"],
}
with open(fichier_du_jeton, encoding="utf-8") as fichier:
    jeton = fichier.read().strip()
requete = urllib.request.Request(
    url, json.dumps(ticket).encode(),
    {"Content-Type": "application/json", "Authorization": "Bearer " + jeton})
with urllib.request.urlopen(requete, timeout=20) as reponse:
    print("ticket", ticket["cle"], "HTTP", reponse.status)
