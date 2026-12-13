"""Audio : prétraitement du micro (Bluetooth de la voiture), détection de la fin de parole, diagnostic.

Tout est en bibliothèque standard, sur du PCM 16 bits signé petit-boutiste (le format des micros des navigateurs
une fois converti, de Whisper et de Piper). Android passe souvent le micro Bluetooth en qualité téléphone
(profil mains libres : 8 kHz, ou 16 kHz en bande large) : le prétraitement coupe le grondement de la route,
remonte le niveau, souvent faible, et ramène tout à 16 kHz pour Whisper. Le diagnostic dit ce que la voiture
envoie vraiment (fréquence utile, niveau, bruit, saturation) pour régler le reste.
"""
import array
import cmath
import math
import sys

from agent_anglais import config

TAUX_WHISPER = 16000
TRAME_MS = 30
PASSE_HAUT_HZ = 100           # sous cette fréquence : grondement de la route et du moteur, pas de voix
CRETE_CIBLE = 0.7 * 32767     # niveau visé après normalisation (environ -3 dBFS)
GAIN_MAX = 12.0               # au-delà, on amplifierait surtout le bruit
PREROLL_MS = 300              # audio gardé avant le début détecté de la parole


def echantillons(pcm, canaux=1):
    """Octets PCM 16 bits -> liste d'entiers mono (moyenne des canaux)."""
    if not isinstance(pcm, (bytes, bytearray, memoryview)):
        raise ValueError("audio attendu en octets PCM 16 bits")
    donnees = bytes(pcm)
    if len(donnees) % 2:
        donnees = donnees[:-1]
    a = array.array("h")
    a.frombytes(donnees)
    if sys.byteorder == "big":
        a.byteswap()
    canaux = max(1, int(canaux or 1))
    if canaux == 1:
        return a.tolist()
    n = len(a) // canaux
    return [sum(a[i * canaux:(i + 1) * canaux]) // canaux for i in range(n)]


def vers_octets(valeurs):
    """Liste de nombres -> octets PCM 16 bits petit-boutiste (valeurs bornées, jamais de débordement)."""
    a = array.array("h", (max(-32768, min(32767, int(round(v)))) for v in valeurs))
    if sys.byteorder == "big":
        a.byteswap()
    return a.tobytes()


def passe_haut(x, taux, frequence=PASSE_HAUT_HZ):
    """Filtre passe-haut du premier ordre : retire la composante continue et le grondement grave."""
    if not x:
        return []
    rc = 1.0 / (2 * math.pi * frequence)
    dt = 1.0 / taux
    a = rc / (rc + dt)
    y, precedent_x, precedent_y = [], float(x[0]), 0.0
    for v in x:
        precedent_y = a * (precedent_y + v - precedent_x)
        precedent_x = v
        y.append(precedent_y)
    return y


def reechantillonner(x, taux_entree, taux_sortie):
    """Changement de fréquence par interpolation linéaire, avec un lissage avant une réduction (anti-repliement)."""
    if taux_entree == taux_sortie or not x:
        return list(x)
    if taux_sortie < taux_entree:
        largeur = int(round(taux_entree / taux_sortie))
        if largeur > 1:   # moyenne glissante : coupe ce qui se replierait au-dessus de la nouvelle fréquence
            somme, lisse = 0.0, []
            for i, v in enumerate(x):
                somme += v
                if i >= largeur:
                    somme -= x[i - largeur]
                lisse.append(somme / min(i + 1, largeur))
            x = lisse
    rapport = taux_entree / taux_sortie
    n = int(len(x) / rapport)
    sortie, dernier = [], len(x) - 1
    for i in range(n):
        position = i * rapport
        j = int(position)
        if j >= dernier:
            sortie.append(x[dernier])
        else:
            f = position - j
            sortie.append(x[j] * (1 - f) + x[j + 1] * f)
    return sortie


def normaliser(x, crete_cible=CRETE_CIBLE, gain_max=GAIN_MAX):
    """Ramène la crête au niveau visé, sans dépasser un gain maximal. Renvoie (signal, gain)."""
    crete = max((abs(v) for v in x), default=0)
    if crete < 1:
        return list(x), 1.0
    gain = min(gain_max, crete_cible / crete)
    return [v * gain for v in x], gain


def pretraiter(pcm, taux, canaux=1):
    """Micro (toute fréquence, mono ou stéréo) -> PCM 16 kHz mono prêt pour Whisper, et ce qui a été fait."""
    taux = int(taux or 0)
    if taux < 8000 or taux > 96000:
        raise ValueError("fréquence d'échantillonnage hors limites (8 000 à 96 000 Hz)")
    x = echantillons(pcm, canaux)
    satures = sum(1 for v in x if v >= 32767 or v <= -32768) / max(1, len(x))
    x = passe_haut(x, taux)
    x = reechantillonner(x, taux, TAUX_WHISPER)
    x, gain = normaliser(x)
    infos = {"taux_origine": taux, "duree_s": round(len(x) / TAUX_WHISPER, 2), "gain": round(gain, 2),
             "bande_etroite": taux <= 8000, "saturation": round(satures, 4)}
    return vers_octets(x), infos


def _rms(trame):
    return math.sqrt(sum(v * v for v in trame) / len(trame)) if trame else 0.0


def trames_rms(x, taux, trame_ms=TRAME_MS):
    n = max(1, int(taux * trame_ms / 1000))
    return [_rms(x[i:i + n]) for i in range(0, len(x) - n + 1, n)]


def _seuil_parole(plancher):
    return max(plancher * 3.0, 300.0)


def silence_final_ms(pcm, taux=TAUX_WHISPER):
    """Silence à la fin d'un enregistrement déjà découpé : durée écoulée entre la fin de la parole et la fin de
    l'audio (ce que l'utilisatrice a attendu avant que la phrase soit prise)."""
    niveaux = trames_rms(echantillons(pcm), taux)
    if not niveaux:
        return 0
    plancher = sorted(niveaux)[len(niveaux) // 10]
    seuil = _seuil_parole(plancher)
    silence = 0
    for niveau in reversed(niveaux):
        if niveau > seuil:
            break
        silence += 1
    return silence * TRAME_MS if silence < len(niveaux) else 0


class DetecteurParole:
    """Détection de la fin de parole par l'énergie, avec un plancher de bruit qui suit celui de la voiture.

    `ajouter(pcm)` reçoit l'audio brut du micro au fil de l'eau (PCM 16 bits mono à la fréquence `taux`) et renvoie la
    liste des phrases terminées : {"pcm": octets, "taux": taux, "vad_ms": silence attendu entre la fin de la parole et
    la détection}, à passer telles quelles à `tour_audio`."""

    def __init__(self, silence_fin_ms=None, taux=TAUX_WHISPER):
        if not 8000 <= int(taux) <= 96000:
            raise ValueError("fréquence d'échantillonnage hors limites (8 000 à 96 000 Hz)")
        self.taux = int(taux)
        self.n = int(self.taux * TRAME_MS / 1000)
        # Silence de fin de phrase : ANGLAIS_SILENCE_FIN_MS (700 ms par défaut), sauf valeur donnée ici.
        silence_fin_ms = config.silence_fin_ms() if silence_fin_ms is None else silence_fin_ms
        self.silence_fin = max(1, int(silence_fin_ms / TRAME_MS))
        self.plancher = None
        self.octet = b""       # octet isolé d'un morceau de taille impaire, gardé pour le morceau suivant
        self.reste = []
        self.avant = []        # trames gardées avant la parole (pré-enroulement)
        self.phrase = []
        self.parole = 0        # trames de parole consécutives
        self.silence = 0
        self.en_cours = False

    def _trame(self, trame):
        niveau = _rms(trame)
        if self.plancher is None:
            self.plancher = niveau
        elif niveau < self.plancher:
            self.plancher = 0.7 * self.plancher + 0.3 * niveau      # le bruit baisse : suivi rapide
        elif not self.en_cours:
            self.plancher = 0.995 * self.plancher + 0.005 * niveau  # hors parole : lente remontée
        est_parole = niveau > _seuil_parole(self.plancher)
        if not self.en_cours:
            self.avant.append(trame)
            self.avant = self.avant[-max(1, PREROLL_MS // TRAME_MS):]
            self.parole = self.parole + 1 if est_parole else 0
            if self.parole >= 2:
                self.en_cours, self.phrase, self.silence = True, [v for t in self.avant for v in t], 0
                self.avant = []
            return None
        self.phrase.extend(trame)
        if est_parole:
            self.silence = 0
            return None
        self.silence += 1
        if self.silence < self.silence_fin:
            return None
        # L'audio arrive en temps réel : l'attente est la durée du silence reçu (le calcul, lui, est négligeable).
        phrase = {"pcm": vers_octets(self.phrase), "taux": self.taux, "vad_ms": self.silence * TRAME_MS}
        self.en_cours, self.phrase, self.parole, self.silence = False, [], 0, 0
        return phrase

    def ajouter(self, pcm):
        if not isinstance(pcm, (bytes, bytearray, memoryview)):
            raise ValueError("audio attendu en octets PCM 16 bits")
        donnees = self.octet + bytes(pcm)
        coupe = len(donnees) - len(donnees) % 2
        self.octet = donnees[coupe:]
        self.reste.extend(echantillons(donnees[:coupe]))
        phrases, debut = [], 0
        while len(self.reste) - debut >= self.n:
            fin = self._trame(self.reste[debut:debut + self.n])
            debut += self.n
            if fin:
                phrases.append(fin)
        del self.reste[:debut]
        return phrases


# ---------- diagnostic du micro (premier essai dans la voiture) ----------

def _fft(x):
    n = len(x)
    if n == 1:
        return [complex(x[0])]
    pairs, impairs = _fft(x[0::2]), _fft(x[1::2])
    t = [cmath.exp(-2j * math.pi * k / n) * impairs[k] for k in range(n // 2)]
    return [pairs[k] + t[k] for k in range(n // 2)] + [pairs[k] - t[k] for k in range(n // 2)]


def _part_au_dessus(x, taux, frequences, taille=512, trames_max=40):
    """Part de l'énergie au-dessus de chaque fréquence (trames de parole seulement)."""
    trames = [x[i:i + taille] for i in range(0, len(x) - taille + 1, taille)]
    trames.sort(key=_rms, reverse=True)
    trames = trames[:trames_max]
    if not trames:
        return {f: 0.0 for f in frequences}
    fenetre = [0.5 - 0.5 * math.cos(2 * math.pi * i / (taille - 1)) for i in range(taille)]
    spectre = [0.0] * (taille // 2)
    for t in trames:
        for k, c in enumerate(_fft([v * w for v, w in zip(t, fenetre)])[:taille // 2]):
            spectre[k] += abs(c) ** 2
    total = sum(spectre[1:]) or 1.0
    pas = taux / taille
    return {f: sum(spectre[k] for k in range(1, taille // 2) if k * pas >= f) / total for f in frequences}


def _db(valeur):
    return round(20 * math.log10(max(valeur, 1e-9) / 32768), 1)


def diagnostic(pcm, taux, canaux=1):
    """Ce que le micro envoie vraiment : bande utile, niveaux, bruit, saturation, et les réglages conseillés."""
    taux = int(taux or 0)
    if taux < 8000 or taux > 96000:
        raise ValueError("fréquence d'échantillonnage hors limites (8 000 à 96 000 Hz)")
    x = echantillons(pcm, canaux)
    duree = len(x) / taux
    if duree < 2:
        raise ValueError("enregistrement trop court (2 secondes au moins, 20 à 30 conseillées)")
    niveaux = sorted(trames_rms(x, taux))
    bruit = niveaux[len(niveaux) // 10]
    voix = niveaux[min(len(niveaux) - 1, len(niveaux) * 9 // 10)]
    crete = max(abs(v) for v in x)
    satures = sum(1 for v in x if v >= 32767 or v <= -32768) / len(x)
    parts = _part_au_dessus(x, taux, [3800, 7500])
    if taux <= 8000 or parts[3800] < 0.005:
        bande = "etroite"
        texte_bande = "bande étroite (qualité téléphone, 8 kHz utiles) : le micro Bluetooth est en mode mains libres"
    elif taux <= 16000 or parts[7500] < 0.005:
        bande = "large"
        texte_bande = "bande large (16 kHz utiles, mains libres haute définition)"
    else:
        bande = "pleine"
        texte_bande = "pleine bande (micro du téléphone ou liaison de qualité musique)"
    rsb = round(20 * math.log10(max(voix, 1.0) / max(bruit, 1.0)), 1)
    conseils = []
    if bande == "etroite":
        conseils.append("Garder small.en (plus robuste que base.en sur un son téléphone) ; parler un peu plus "
                        "lentement et articuler les fins de mots.")
        conseils.append("Régler ANGLAIS_TAUX_SORTIE=16000 : la voix revient elle aussi en qualité téléphone.")
    if _db(voix) < -35:
        conseils.append("Niveau de voix faible : le prétraitement l'amplifie (gain plafonné) ; rapprocher le "
                        "téléphone ou vérifier le micro de la voiture.")
    if rsb < 10:
        conseils.append("Bruit élevé (route, ventilation) : baisser la ventilation, fenêtres fermées ; envisager "
                        "d'allonger ANGLAIS_SILENCE_FIN_MS si les phrases sont coupées.")
    if satures > 0.001:
        conseils.append("Saturation : le son est écrêté, baisser le gain du micro ou parler moins près.")
    if not conseils:
        conseils.append("Son exploitable tel quel.")
    resume = (f"Micro : {texte_bande}. Fréquence reçue {taux} Hz, {duree:.0f} s ; voix {_db(voix)} dBFS, "
              f"bruit {_db(bruit)} dBFS (écart {rsb} dB) ; crête {_db(crete)} dBFS ; saturation "
              f"{satures * 100:.2f} %.")
    return {"resume": resume, "bande": bande, "taux": taux, "duree_s": round(duree, 1), "voix_dbfs": _db(voix),
            "bruit_dbfs": _db(bruit), "ecart_db": rsb, "crete_dbfs": _db(crete),
            "saturation": round(satures, 4), "energie_au_dessus_4khz": round(parts[3800], 4),
            "energie_au_dessus_8khz": round(parts[7500], 4), "conseils": conseils}
