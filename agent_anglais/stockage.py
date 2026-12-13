"""Données de l'agent : un fichier JSON dans son dossier (séances, bilans, mesures de latence).

Écriture atomique (fichier temporaire puis remplacement) et verrou : l'agent chef peut l'appeler depuis plusieurs
fils. Aucun secret n'y est rangé. Ce que l'utilisatrice dit n'y reste que le temps d'une séance (fenêtre de
conversation) : à la fin de la séance, seul le bilan est gardé.
"""
import json
import os
import tempfile
import threading

from agent_anglais import config
from agent_anglais.erreurs import ErreurAnglais

FICHIER = "anglais.json"
VERSION = 1
MESURES_MAX = 300
_verrou = threading.RLock()


def _vide():
    return {"version": VERSION, "seances": {}, "mesures": [], "debut_programme": ""}


def chemin():
    return os.path.join(config.dossier_donnees(), FICHIER)


def lire():
    """Toutes les données (copie). Fichier absent : données vides, sans rien créer."""
    with _verrou:
        try:
            with open(chemin(), encoding="utf-8") as f:
                donnees = json.load(f)
        except FileNotFoundError:
            return _vide()
        except (OSError, ValueError):
            raise ErreurAnglais("Les données de l'agent anglais sont illisibles : rien n'a été modifié.") from None
        if not isinstance(donnees, dict):
            raise ErreurAnglais("Les données de l'agent anglais sont illisibles : rien n'a été modifié.")
        for cle, defaut in _vide().items():
            if cle != "version" and not isinstance(donnees.get(cle), type(defaut)):
                donnees[cle] = defaut
        donnees["version"] = VERSION
        return donnees


def ecrire(donnees):
    with _verrou:
        dossier = config.dossier_donnees()
        donnees["mesures"] = donnees.get("mesures", [])[-MESURES_MAX:]
        try:
            os.makedirs(dossier, exist_ok=True)
            fd, tmp = tempfile.mkstemp(prefix=".anglais-", suffix=".json", dir=dossier)
            try:
                with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as f:
                    json.dump(donnees, f, ensure_ascii=False, indent=1, sort_keys=True)
                os.replace(tmp, chemin())
            except BaseException:
                try:
                    os.unlink(tmp)
                except OSError:
                    pass
                raise
        except OSError:
            raise ErreurAnglais("Impossible d'enregistrer les données de l'agent anglais "
                                "(dossier non accessible en écriture).") from None


class modification:
    """Bloc `with stockage.modification() as d:` : lit, laisse modifier, écrit si aucune exception."""

    def __enter__(self):
        _verrou.acquire()
        try:
            self.donnees = lire()
        except BaseException:
            _verrou.release()
            raise
        return self.donnees

    def __exit__(self, type_exc, exc, tb):
        try:
            if type_exc is None:
                ecrire(self.donnees)
        finally:
            _verrou.release()
        return False
