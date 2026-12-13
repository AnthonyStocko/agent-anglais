"""Synthèse vocale : Piper en local, plusieurs accents, débit réglable (length_scale).

Les voix sont chargées à la demande et gardées au plus deux à la fois (la plus anciennement utilisée est libérée)
pour tenir la mémoire du serveur. Les fichiers des voix (<nom>.onnx et <nom>.onnx.json) sont posés à l'avance dans
ANGLAIS_PIPER_DIR : l'agent ne télécharge rien.

piper-tts n'est importé qu'au premier usage : il s'installe avec l'option « voix » du paquet.
"""
import collections
import os
import threading

from agent_anglais import audio, config
from agent_anglais.erreurs import ErreurAnglais

CACHE_MAX = 2
VOIX = {
    "us": {"modele": "en_US-lessac-medium", "libelle": "américaine"},
    "gb": {"modele": "en_GB-cori-medium", "libelle": "britannique (sud de l'Angleterre)"},
    "ecosse": {"modele": "en_GB-alba-medium", "libelle": "écossaise"},
    "nord": {"modele": "en_GB-northern_english_male-medium", "libelle": "nord de l'Angleterre"},
}
VITESSE_MIN, VITESSE_MAX = 0.7, 1.8


def cle_voix(voix):
    cle = str(voix or config.valeur("ANGLAIS_VOIX") or config.VOIX_DEFAUT).strip().lower()
    if cle not in VOIX:
        raise ErreurAnglais("Voix inconnue : " + ", ".join(f"{k} ({v['libelle']})" for k, v in VOIX.items()) + ".")
    return cle


def borner_vitesse(vitesse):
    try:
        return round(max(VITESSE_MIN, min(VITESSE_MAX, float(vitesse))), 2)
    except (TypeError, ValueError):
        return config.vitesse()


def voix_installees():
    dossier = config.dossier_piper()
    return [cle for cle, v in VOIX.items() if os.path.isfile(os.path.join(dossier, v["modele"] + ".onnx"))]


class Synthetiseur:
    """Texte -> morceaux d'audio PCM 16 bits mono : [(octets, taux)]."""

    def __init__(self, cache_max=CACHE_MAX):
        self._verrou = threading.Lock()
        self._cache = collections.OrderedDict()
        self.cache_max = cache_max

    def charges(self):
        return list(self._cache)

    def _voix(self, cle):
        if cle in self._cache:
            self._cache.move_to_end(cle)
            return self._cache[cle]
        try:
            PiperVoice = _piper_module().PiperVoice
        except ImportError:
            raise ErreurAnglais("Synthèse vocale indisponible : installe l'option « voix » de l'agent anglais "
                                "(piper-tts).") from None
        chemin = os.path.join(config.dossier_piper(), VOIX[cle]["modele"] + ".onnx")
        if not os.path.isfile(chemin):
            raise ErreurAnglais(f"Voix {cle} absente : pose {VOIX[cle]['modele']}.onnx et son .onnx.json dans le "
                                "dossier des voix Piper.")
        while len(self._cache) >= self.cache_max:
            self._cache.popitem(last=False)   # libère la voix la moins récemment utilisée
        try:
            self._cache[cle] = PiperVoice.load(chemin)
        except Exception as e:
            print(f"Agent anglais : voix {cle} non chargée ({type(e).__name__})", flush=True)
            raise ErreurAnglais(f"La voix {cle} n'a pas pu être chargée.") from None
        return self._cache[cle]

    def synthetiser(self, texte, voix=None, vitesse=None):
        cle = cle_voix(voix)
        vitesse = borner_vitesse(config.vitesse() if vitesse is None else vitesse)
        with self._verrou:
            modele = self._voix(cle)
            try:
                morceaux = list(_piper(modele, texte, vitesse))
            except ErreurAnglais:
                raise
            except Exception as e:
                print(f"Agent anglais : synthèse en échec ({type(e).__name__})", flush=True)
                raise ErreurAnglais("La synthèse vocale a échoué.") from None
        return morceaux


def _piper_module():
    """Paquet de Piper : `piper_tts` depuis la version 1.9, `piper` avant."""
    try:
        import piper_tts
        return piper_tts
    except ImportError:
        import piper
        return piper


def _piper(modele, texte, vitesse):
    """Appel à Piper, quelle que soit sa version (1.3 et après : synthesize + SynthesisConfig ; avant : flux brut)."""
    SynthesisConfig = getattr(_piper_module(), "SynthesisConfig", None)
    if SynthesisConfig is not None:
        for morceau in modele.synthesize(texte, syn_config=SynthesisConfig(length_scale=vitesse)):
            yield bytes(morceau.audio_int16_bytes), int(morceau.sample_rate)
        return
    taux = int(modele.config.sample_rate)
    for octets in modele.synthesize_stream_raw(texte, length_scale=vitesse):
        yield bytes(octets), taux


def moteur():
    """Moteur de synthèse : celui fourni par `configurer`, sinon Piper (créé une fois)."""
    s = config.branchement("synthetiseur")
    if s is None:
        s = Synthetiseur()
        config.fixer("synthetiseur", s)
    return s


def synthetiser(texte, voix=None, vitesse=None):
    """Audio d'un texte, à la fréquence de sortie imposée s'il y en a une (ANGLAIS_TAUX_SORTIE)."""
    morceaux = moteur().synthetiser(texte, voix=voix, vitesse=vitesse)
    cible = config.taux_sortie()
    if not cible:
        return morceaux
    return [(o if t == cible else audio.vers_octets(audio.reechantillonner(audio.echantillons(o), t, cible)), cible)
            for o, t in morceaux]
