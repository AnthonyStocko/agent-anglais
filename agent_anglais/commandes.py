"""Commandes vocales rapides, reconnues sans le modèle juste après la transcription.

« repeat », « slower » (et « faster »), « pause », « resume » : traitées ici, de façon déterministe, sans appel au
modèle et sans entrer dans l'historique de la conversation. Seul « how do you say… » part au modèle, hors du
contexte de la séance. Une commande n'est reconnue que si la phrase entière en est une (quelques mots de politesse
mis à part) : « we repeat the sprint review » reste une phrase de conversation.
"""
import re

REPETER, PLUS_LENT, PLUS_VITE, PAUSE, REPRENDRE, TRADUIRE = (
    "repeter", "plus_lent", "plus_vite", "pause", "reprendre", "comment_dire")

_FORMULES = {
    REPETER: {"repeat", "repeat that", "repeat it", "repeat again", "say that again", "say it again", "again",
              "one more time", "come again", "pardon", "repeat the question", "repeat the last sentence"},
    PLUS_LENT: {"slower", "slow down", "more slowly", "slowly", "speak slower", "speak more slowly", "talk slower",
                "slower speed"},
    PLUS_VITE: {"faster", "speed up", "speak faster", "talk faster", "quicker", "normal speed"},
    PAUSE: {"pause", "stop", "wait", "hold on", "take a break", "pause the session"},
    REPRENDRE: {"resume", "continue", "go on", "carry on", "let's continue", "lets continue", "i'm back", "im back",
                "back", "let's go", "lets go", "resume the session"},
}
_POLITESSE = ["can you", "could you", "would you", "will you", "please", "a bit", "a little", "little bit",
              "okay", "ok", "sorry", "um", "uh", "so", "teacher", "hey", "just"]
_TRADUIRE = re.compile(r"^(?:how (?:do|can|would|should) (?:you|i|we) say|what(?: is|'s|s) the english (?:for|word for)"
                       r"|how to say|what(?: is|'s|s) the word for)\s+(.+?)(?:\s+in english)?$")
MOTS_MAX = 6


def normaliser(texte):
    t = str(texte or "").lower().replace("’", "'")
    t = re.sub(r"[^a-z0-9' ]+", " ", t)
    return " ".join(t.split())


def reconnaitre(texte):
    """-> {"commande": nom, "expression": texte à traduire (comment_dire)} ou None."""
    t = normaliser(texte)
    if not t:
        return None
    m = _TRADUIRE.match(t)
    if m:
        expression = str(texte).strip()
        # On garde la casse et les accents d'origine : on retire seulement la formule d'appel.
        brut = re.sub(r"^\W*(?:how (?:do|can|would|should) (?:you|i|we) say|what(?: is|'s|’s| s) the english "
                      r"(?:for|word for)|how to say|what(?: is|'s|’s| s) the word for)\W*", "", expression,
                      flags=re.I)
        brut = re.sub(r"\s*\bin english\W*$", "", brut, flags=re.I).strip(" ?.!\"'«»")
        return {"commande": TRADUIRE, "expression": (brut or m.group(1))[:200]}
    if len(t.split()) > MOTS_MAX:
        return None
    reste = f" {t} "
    for formule in _POLITESSE:
        reste = reste.replace(f" {formule} ", " ")
    reste = " ".join(reste.split())
    for commande, formules in _FORMULES.items():
        if reste in formules:
            return {"commande": commande}
    return None
