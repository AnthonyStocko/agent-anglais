"""Découpage en phrases du texte qui arrive du modèle, pour lancer la synthèse vocale de la première phrase sans
attendre la fin de la réponse."""
import re

ABREVIATIONS = {"e.g", "i.e", "etc", "mr", "mrs", "ms", "dr", "vs", "approx", "st", "jr", "sr", "inc", "ltd"}
_FIN = re.compile(r"[.!?…]+[\"')\]]*(?=\s)")
_PAUSE = re.compile(r"[,;:—–](?=\s)")
PREMIERE_MIN = 40   # la première phrase peut s'arrêter sur une virgule passé cette longueur : réponse plus tôt


class Decoupeur:
    """`ajouter(morceau)` -> phrases complètes ; `terminer()` -> ce qui reste."""

    def __init__(self):
        self.tampon = ""
        self.emises = 0

    def _coupure(self):
        for m in _FIN.finditer(self.tampon):
            avant = self.tampon[:m.start()].rsplit(None, 1)
            mot = avant[-1].lower().strip("(\"'") if avant else ""
            if m.group().startswith(".") and (mot in ABREVIATIONS or len(mot) == 1 and mot.isalpha()):
                continue
            return m.end()
        if self.emises == 0 and len(self.tampon) >= PREMIERE_MIN:
            for m in _PAUSE.finditer(self.tampon):
                if m.end() >= PREMIERE_MIN // 2:
                    return m.end()
        return None

    def ajouter(self, morceau):
        self.tampon += str(morceau or "")
        phrases = []
        while True:
            fin = self._coupure()
            if fin is None:
                return phrases
            phrase, self.tampon = self.tampon[:fin].strip(), self.tampon[fin:].lstrip()
            if phrase:
                phrases.append(phrase)
                self.emises += 1

    def terminer(self):
        reste, self.tampon = self.tampon.strip(), ""
        if reste:
            self.emises += 1
            return [reste]
        return []
