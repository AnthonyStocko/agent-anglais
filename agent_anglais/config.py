"""Configuration de l'agent anglais.

Les valeurs viennent de l'agent chef (`configurer`, en mémoire seulement : sa configuration chiffrée) ou, à défaut,
de l'environnement de son processus. Aucune valeur n'est écrite sur disque ni dans un message ; l'agent n'a pas de
fichier .env.

L'agent chef fournit aussi ses branchements : lecture de la mémoire commune (`memoire`), écriture dans l'espace
« anglais » (`retenir`) et suivi des jetons (`suivre_jetons`). Les tests (ou un autre hôte) peuvent fournir le client
du modèle, le moteur de transcription et celui de synthèse vocale.
"""
import os
import threading

_verrou = threading.Lock()
_etat = {"valeurs": None, "memoire": None, "retenir": None, "suivre_jetons": None,
         "client_llm": None, "client_fourni": False, "transcripteur": None, "synthetiseur": None}

MODELE_LLM = "claude-haiku-5-5"
WHISPER_MODELE = "small.en"
WHISPER_SECOURS = "base.en"
VOIX_DEFAUT = "us"
VITESSE_DEFAUT = 1.0          # length_scale de Piper : 1.0 = débit normal, plus grand = plus lent
FENETRE_ECHANGES = 6          # échanges (question + réponse) gardés dans l'historique envoyé au modèle
SILENCE_FIN_MS = 700          # silence qui marque la fin d'une phrase de l'utilisatrice (détection de parole)
BUDGET_LATENCE_MS = 5000      # objectif : fin de la phrase -> début de la réponse vocale
CONFIANCE_MOT_MIN = 0.5       # sous ce score, un mot est signalé comme mal compris (retour de prononciation)

# Réglages lus par l'agent : schéma publié pour la carte « Configuration » de l'agent chef (noms et aides
# seulement, jamais de valeur). DATA_DIR, déjà réglé pour l'agent chef, est aussi lu.
SCHEMA_CONFIGURATION = {
    "agent": "anglais",
    "description": "Réglages de l'agent anglais (bibliothèque exécutée dans l'agent chef) : professeur d'anglais oral.",
    "champs": {
        "ANGLAIS_MOTEUR": {
            "libelle": "Accès au modèle",
            "secret": False,
            "obligatoire": False,
            "aide": "claude_code (par défaut) : ton abonnement Claude, par Claude Code. api : l'API Claude, "
                    "facturée au crédit de la console Anthropic (clé ANTHROPIC_API_KEY).",
        },
        "CLAUDE_CODE_OAUTH_TOKEN": {
            "libelle": "Jeton Claude Code",
            "secret": True,
            "obligatoire": False,
            "aide": "« claude setup-token » sur ton poste, avec ton abonnement Claude. Vide : celui de l'agent chef.",
        },
        "ANTHROPIC_API_KEY": {
            "libelle": "Clé de l'API Claude",
            "secret": True,
            "obligatoire": False,
            "aide": "Seulement avec ANGLAIS_MOTEUR=api. Clé créée dans la console Anthropic.",
        },
        "ANGLAIS_MODELE_LLM": {
            "libelle": "Modèle de conversation",
            "secret": False,
            "obligatoire": False,
            "aide": f"Par défaut : {MODELE_LLM}.",
        },
        "ANGLAIS_DATE_ENTRETIEN": {
            "libelle": "Date de l'entretien en anglais",
            "secret": False,
            "obligatoire": False,
            "aide": "Format AAAA-MM-JJ. Sert au compte à rebours et à la progression du programme.",
        },
        "ANGLAIS_DIR": {
            "libelle": "Dossier des données de l'agent anglais",
            "secret": False,
            "obligatoire": False,
            "aide": "Séances, bilans et mesures de latence. Par défaut : DATA_DIR/anglais.",
        },
        "ANGLAIS_WHISPER_MODELE": {
            "libelle": "Modèle de reconnaissance vocale",
            "secret": False,
            "obligatoire": False,
            "aide": f"faster-whisper, en int8 sur le processeur. Par défaut : {WHISPER_MODELE}.",
        },
        "ANGLAIS_WHISPER_SECOURS": {
            "libelle": "Modèle de reconnaissance vocale de secours",
            "secret": False,
            "obligatoire": False,
            "aide": f"Plus léger, pris si la transcription dépasse le seuil de bascule. Par défaut : {WHISPER_SECOURS}.",
        },
        "ANGLAIS_WHISPER_SEUIL_BASCULE_MS": {
            "libelle": "Seuil de bascule vers le modèle de secours (ms)",
            "secret": False,
            "obligatoire": False,
            "aide": "Vide : pas de bascule. À fixer après une première mesure réelle (voir « mesures » : un seuil "
                    "conseillé y est calculé d'après les temps mesurés des autres étapes).",
        },
        "ANGLAIS_WHISPER_DIR": {
            "libelle": "Dossier des modèles faster-whisper",
            "secret": False,
            "obligatoire": False,
            "aide": "Par défaut : DATA_DIR/anglais/modeles/whisper (téléchargés au premier usage).",
        },
        "ANGLAIS_WHISPER_THREADS": {
            "libelle": "Fils de calcul de la transcription",
            "secret": False,
            "obligatoire": False,
            "aide": "Par défaut : choix de faster-whisper. L'i5-10500 a 6 cœurs.",
        },
        "ANGLAIS_PIPER_DIR": {
            "libelle": "Dossier des voix Piper",
            "secret": False,
            "obligatoire": False,
            "aide": "Fichiers <voix>.onnx et <voix>.onnx.json. Par défaut : DATA_DIR/anglais/modeles/piper.",
        },
        "ANGLAIS_VOIX": {
            "libelle": "Voix par défaut",
            "secret": False,
            "obligatoire": False,
            "aide": "us (américaine), gb (britannique), ecosse ou nord (autres accents britanniques). Par défaut : us.",
        },
        "ANGLAIS_VITESSE": {
            "libelle": "Débit de la voix (length_scale)",
            "secret": False,
            "obligatoire": False,
            "aide": "1.0 = normal ; 1.3 = plus lent ; 0.9 = plus rapide (de 0.7 à 1.8).",
        },
        "ANGLAIS_FENETRE_ECHANGES": {
            "libelle": "Échanges gardés dans la conversation",
            "secret": False,
            "obligatoire": False,
            "aide": f"Fenêtre glissante envoyée au modèle (de 2 à 20). Par défaut : {FENETRE_ECHANGES}.",
        },
        "ANGLAIS_SILENCE_FIN_MS": {
            "libelle": "Silence de fin de phrase (ms)",
            "secret": False,
            "obligatoire": False,
            "aide": f"Durée de silence qui termine une phrase (de 300 à 2000). Par défaut : {SILENCE_FIN_MS}.",
        },
        "ANGLAIS_TAUX_SORTIE": {
            "libelle": "Fréquence de l'audio produit (Hz)",
            "secret": False,
            "obligatoire": False,
            "aide": "Vide : celle de la voix (22050 Hz en général). 16000 si la voiture ne reçoit que la qualité "
                    "téléphone.",
        },
    },
}


def configurer(valeurs=None, memoire=None, retenir=None, suivre_jetons=None, client_llm=None,
               transcripteur=None, synthetiseur=None):
    """Donne à l'agent sa configuration (dictionnaire nom -> valeur, gardé en mémoire) et ses branchements.

    - `memoire(espace) -> liste` de souvenirs (textes, ou dictionnaires avec une clé « contenu ») : l'agent ne
      demande que « commun », « emploi » (lecture seule) et « anglais » ;
    - `retenir(categorie, texte)` : écrit un souvenir dans l'espace « anglais » (après confirmation seulement) ;
    - `suivre_jetons(**mesure)` : reçoit agent, modele, jetons_entree, jetons_sortie, contexte_caracteres,
      latence_ms après chaque appel au modèle ;
    - `client_llm`, `transcripteur`, `synthetiseur` : moteurs à utiliser à la place des moteurs par défaut.

    `valeurs=None` : l'environnement du processus est lu. Un branchement non fourni garde sa valeur précédente."""
    with _verrou:
        ancienne_cle = cle_api()
        _etat["valeurs"] = None if valeurs is None else {str(k): str(v) for k, v in dict(valeurs).items()
                                                         if v is not None}
        if client_llm is not None:
            _etat["client_llm"], _etat["client_fourni"] = client_llm, True
        elif cle_api() != ancienne_cle and not _etat["client_fourni"]:
            _etat["client_llm"] = None   # clé changée : client recréé au prochain appel
        for nom, fonction in (("memoire", memoire), ("retenir", retenir), ("suivre_jetons", suivre_jetons),
                              ("transcripteur", transcripteur), ("synthetiseur", synthetiseur)):
            if fonction is not None:
                _etat[nom] = fonction


def valeur(nom, defaut=""):
    """Valeur d'un réglage : configuration donnée par l'agent chef, sinon environnement du processus."""
    valeurs = _etat["valeurs"]
    if valeurs is not None and str(valeurs.get(nom, "")).strip():
        return str(valeurs[nom]).strip()
    return (os.getenv(nom) or defaut).strip()


def entier(nom, defaut, mini, maxi):
    try:
        return max(mini, min(maxi, int(float(valeur(nom) or defaut))))
    except ValueError:
        return defaut


def reel(nom, defaut, mini, maxi):
    try:
        return max(mini, min(maxi, float(valeur(nom) or defaut)))
    except ValueError:
        return defaut


def branchement(nom):
    return _etat[nom]


def fixer(nom, objet):
    _etat[nom] = objet


def cle_api():
    """Clé de l'API Claude. Jamais affichée ni journalisée."""
    return valeur("ANTHROPIC_API_KEY")


MOTEURS = ("claude_code", "api")


def moteur():
    """Accès au modèle : « claude_code » (abonnement Claude, par la commande claude) ou « api » (clé de l'API)."""
    choix = valeur("ANGLAIS_MOTEUR").lower().replace("-", "_")
    return choix if choix in MOTEURS else "claude_code"


def jeton_claude_code():
    """Jeton d'abonnement de Claude Code (claude setup-token). Jamais affiché ni journalisé."""
    return valeur("CLAUDE_CODE_OAUTH_TOKEN")


def acces_modele():
    """Ce qui manque pour parler au modèle (message prêt à afficher), ou chaîne vide si rien ne manque."""
    if branchement("client_llm") is not None:
        return ""
    if moteur() == "api":
        return "" if cle_api() else ("Clé de l'API Claude absente : renseigne ANTHROPIC_API_KEY dans la "
                                     "configuration de l'agent anglais, ou passe ANGLAIS_MOTEUR à claude_code.")
    jeton = jeton_claude_code()
    if not jeton:
        return ("Jeton Claude Code absent : renseigne CLAUDE_CODE_OAUTH_TOKEN (obtenu avec « claude setup-token », "
                "ton abonnement Claude) dans la configuration de l'agent anglais ou de l'agent chef.")
    if jeton.startswith("sk-ant-api"):
        return ("CLAUDE_CODE_OAUTH_TOKEN contient une clé de l'API (sk-ant-api…), facturée au crédit : mets le "
                "jeton d'abonnement (sk-ant-oat01-…) donné par « claude setup-token ».")
    import shutil
    if not shutil.which("claude"):
        return "Claude Code est introuvable sur le serveur (commande claude) : il faut l'installer dans l'image."
    return ""


def modele_llm():
    return valeur("ANGLAIS_MODELE_LLM") or MODELE_LLM


def dossier_donnees():
    dossier = valeur("ANGLAIS_DIR")
    if not dossier:
        dossier = os.path.join(valeur("DATA_DIR") or "donnees", "anglais")
    return dossier


def dossier_whisper():
    return valeur("ANGLAIS_WHISPER_DIR") or os.path.join(dossier_donnees(), "modeles", "whisper")


def dossier_piper():
    return valeur("ANGLAIS_PIPER_DIR") or os.path.join(dossier_donnees(), "modeles", "piper")


def seuil_bascule_ms():
    """Seuil de bascule vers le modèle de secours, ou None tant qu'il n'a pas été fixé après mesure."""
    brut = valeur("ANGLAIS_WHISPER_SEUIL_BASCULE_MS")
    try:
        seuil = int(float(brut)) if brut else 0
    except ValueError:
        return None
    return seuil if seuil > 0 else None


def vitesse():
    return reel("ANGLAIS_VITESSE", VITESSE_DEFAUT, 0.7, 1.8)


def fenetre_echanges():
    return entier("ANGLAIS_FENETRE_ECHANGES", FENETRE_ECHANGES, 2, 20)


def silence_fin_ms():
    return entier("ANGLAIS_SILENCE_FIN_MS", SILENCE_FIN_MS, 300, 2000)


def taux_sortie():
    """Fréquence imposée à l'audio produit, ou None (celle de la voix)."""
    brut = valeur("ANGLAIS_TAUX_SORTIE")
    try:
        taux = int(float(brut)) if brut else 0
    except ValueError:
        return None
    return taux if 8000 <= taux <= 48000 else None
