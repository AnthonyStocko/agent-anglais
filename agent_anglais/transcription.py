"""Reconnaissance vocale : faster-whisper en local, sur le processeur, en int8.

Modèle principal small.en (ANGLAIS_WHISPER_MODELE) ; modèle de secours base.en (ANGLAIS_WHISPER_SECOURS), pris
seulement si un seuil de bascule a été fixé (ANGLAIS_WHISPER_SEUIL_BASCULE_MS) après une première mesure réelle et
que la médiane des dernières transcriptions le dépasse. Un seul modèle est chargé à la fois (8 Go de mémoire sur le
serveur). Chaque mot est rendu avec son score de confiance.

faster-whisper n'est importé qu'au premier usage : il s'installe avec l'option « voix » du paquet
(`pip install "agent-anglais[voix]"`).
"""
import statistics
import threading
import time

from agent_anglais import config
from agent_anglais.erreurs import ErreurAnglais

DERNIERES_MESURES = 5    # médiane sur les dernières transcriptions, pour qu'un seul pic ne fasse pas basculer


class Transcripteur:
    """Transcription d'un audio 16 kHz mono (PCM 16 bits) en anglais : texte et mots avec leur confiance."""

    def __init__(self):
        self._verrou = threading.Lock()
        self._modele = None
        self._nom_charge = ""
        self.secours_actif = False
        self.durees_ms = []

    def nom_modele(self):
        if self.secours_actif:
            return config.valeur("ANGLAIS_WHISPER_SECOURS") or config.WHISPER_SECOURS
        return config.valeur("ANGLAIS_WHISPER_MODELE") or config.WHISPER_MODELE

    def _charger(self):
        nom = self.nom_modele()
        if self._modele is not None and self._nom_charge == nom:
            return self._modele
        try:
            from faster_whisper import WhisperModel
        except ImportError:
            raise ErreurAnglais("Reconnaissance vocale indisponible : installe l'option « voix » de l'agent anglais "
                                "(faster-whisper).") from None
        self._modele = None   # libère l'ancien modèle avant d'en charger un autre
        options = {"device": "cpu", "compute_type": "int8", "download_root": config.dossier_whisper()}
        threads = config.entier("ANGLAIS_WHISPER_THREADS", 0, 0, 64)
        if threads:
            options["cpu_threads"] = threads
        try:
            self._modele = WhisperModel(nom, **options)
        except Exception as e:
            print(f"Agent anglais : modèle de transcription non chargé ({type(e).__name__})", flush=True)
            raise ErreurAnglais(f"Le modèle de reconnaissance vocale {nom} n'a pas pu être chargé.") from None
        self._nom_charge = nom
        return self._modele

    def _surveiller(self, duree_ms):
        """Bascule vers le modèle de secours si le seuil, fixé après mesure, est dépassé de façon durable."""
        self.durees_ms = (self.durees_ms + [duree_ms])[-DERNIERES_MESURES:]
        seuil = config.seuil_bascule_ms()
        if seuil is None or self.secours_actif or len(self.durees_ms) < DERNIERES_MESURES:
            return False
        if statistics.median(self.durees_ms) <= seuil:
            return False
        self.secours_actif, self.durees_ms = True, []
        print(f"Agent anglais : transcription au-dessus du seuil ({seuil} ms), bascule vers {self.nom_modele()}",
              flush=True)
        return True

    def transcrire(self, pcm16k):
        """-> {texte, mots: [{mot, debut, fin, confiance}], modele, duree_ms, bascule}."""
        with self._verrou:
            modele = self._charger()
            try:
                import numpy
                audio = numpy.frombuffer(bytes(pcm16k), dtype="<i2").astype(numpy.float32) / 32768.0
            except ImportError:
                raise ErreurAnglais("Reconnaissance vocale indisponible : numpy manque.") from None
            debut = time.monotonic()
            try:
                segments, _ = modele.transcribe(audio, language="en", beam_size=1, word_timestamps=True,
                                                condition_on_previous_text=False, vad_filter=False)
                segments = list(segments)   # la transcription se fait pendant ce parcours
            except Exception as e:
                print(f"Agent anglais : transcription en échec ({type(e).__name__})", flush=True)
                raise ErreurAnglais("La transcription a échoué : réessaie.") from None
            duree_ms = int((time.monotonic() - debut) * 1000)
            nom = self._nom_charge
            bascule = self._surveiller(duree_ms)
        mots = []
        for s in segments:
            for m in getattr(s, "words", None) or []:
                mots.append({"mot": str(m.word).strip(), "debut": round(float(m.start), 2),
                             "fin": round(float(m.end), 2), "confiance": round(float(m.probability), 3)})
        texte = " ".join(str(s.text).strip() for s in segments).strip()
        return {"texte": texte, "mots": mots, "modele": nom, "duree_ms": duree_ms, "bascule": bascule}


def moteur():
    """Moteur de transcription : celui fourni par `configurer`, sinon faster-whisper (créé une fois)."""
    t = config.branchement("transcripteur")
    if t is None:
        t = Transcripteur()
        config.fixer("transcripteur", t)
    return t
