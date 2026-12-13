"""Mesure de la latence, étape par étape : détection de fin de parole (VAD), transcription, premier jeton du modèle,
première phrase synthétisée. Chaque tour est journalisé (temps seulement, jamais de contenu) et gardé dans les
données de l'agent pour les statistiques et le choix du seuil de bascule de Whisper."""
import datetime
import math

from agent_anglais import config

ETAPES = [
    ("vad_ms", "fin de parole détectée (VAD)"),
    ("pretraitement_ms", "prétraitement audio"),
    ("transcription_ms", "transcription"),
    ("llm_premier_jeton_ms", "premier jeton du modèle"),
    ("premiere_phrase_ms", "première phrase complète du modèle"),
    ("tts_premiere_phrase_ms", "synthèse de la première phrase"),
    ("total_ms", "fin de la phrase -> début de la réponse vocale"),
]
MESURES_MIN_SEUIL = 10   # transcriptions mesurées avant de proposer un seuil de bascule


def maintenant():
    return datetime.datetime.now().astimezone().isoformat(timespec="seconds")


def journaliser(mesure):
    """Une ligne par tour dans le journal du processus : temps et modèle, aucun contenu."""
    temps = " ".join(f"{cle.removesuffix('_ms')}={mesure[cle]}ms" for cle, _ in ETAPES if cle in mesure)
    alerte = " (au-dessus de l'objectif)" if mesure.get("total_ms", 0) > config.BUDGET_LATENCE_MS else ""
    print(f"Agent anglais : {mesure.get('type', 'tour')} {temps}"
          + (f" whisper={mesure['whisper']}" if mesure.get("whisper") else "") + alerte, flush=True)


def _centile(valeurs, p):
    valeurs = sorted(valeurs)
    if not valeurs:
        return None
    rang = max(0, math.ceil(p / 100 * len(valeurs)) - 1)
    return int(valeurs[rang])


def statistiques(mesures):
    """Médiane et 90e centile de chaque étape, sur les tours avec réponse du modèle."""
    tours = [m for m in mesures if m.get("type") == "tour"]
    etapes = []
    for cle, libelle in ETAPES:
        valeurs = [m[cle] for m in tours if isinstance(m.get(cle), (int, float))]
        if valeurs:
            etapes.append({"etape": cle, "libelle": libelle, "nombre": len(valeurs),
                           "mediane_ms": _centile(valeurs, 50), "p90_ms": _centile(valeurs, 90)})
    totaux = [m["total_ms"] for m in tours if isinstance(m.get("total_ms"), (int, float))]
    depasse = sum(1 for t in totaux if t > config.BUDGET_LATENCE_MS)
    return {"tours": len(tours), "etapes": etapes, "au_dessus_objectif": depasse}


def seuil_conseille(mesures, modele_principal):
    """Seuil de bascule calculé d'après les mesures réelles : l'objectif moins le temps (90e centile) des autres
    étapes. Rien n'est proposé avant MESURES_MIN_SEUIL transcriptions du modèle principal."""
    tours = [m for m in mesures if m.get("type") == "tour" and m.get("whisper") == modele_principal]
    if len(tours) < MESURES_MIN_SEUIL:
        return {"seuil_ms": None, "texte": f"Pas encore assez de mesures du modèle {modele_principal} pour "
                                           f"proposer un seuil de bascule ({len(tours)}/{MESURES_MIN_SEUIL})."}
    autres = 0
    for cle in ("vad_ms", "pretraitement_ms", "premiere_phrase_ms", "tts_premiere_phrase_ms"):
        valeurs = [m[cle] for m in tours if isinstance(m.get(cle), (int, float))]
        autres += _centile(valeurs, 90) or 0
    seuil = config.BUDGET_LATENCE_MS - autres
    transcription = _centile([m["transcription_ms"] for m in tours if "transcription_ms" in m], 90) or 0
    if seuil <= 0:
        return {"seuil_ms": None, "texte": f"Hors transcription, les autres étapes prennent déjà {autres} ms "
                                           "(90e centile) : basculer vers un modèle plus léger ne suffira pas."}
    etat = "dans" if transcription <= seuil else "au-dessus de"
    return {"seuil_ms": seuil, "texte": f"Seuil conseillé : {seuil} ms (objectif {config.BUDGET_LATENCE_MS} ms moins "
                                        f"{autres} ms pour les autres étapes, 90e centile). La transcription mesurée "
                                        f"({transcription} ms, 90e centile) est {etat} ce budget. À reporter dans "
                                        "ANGLAIS_WHISPER_SEUIL_BASCULE_MS si tu veux activer la bascule."}
