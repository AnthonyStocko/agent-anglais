"""Agent anglais : professeur d'anglais oral pour préparer un entretien d'embauche en anglais (informatique, gestion
de projet, agilité), en séances quotidiennes de 10 à 15 minutes, utilisables en voiture (Bluetooth mains libres).

Bibliothèque installée comme dépendance dans l'agent chef (agent-manager) et appelée dans son processus, sans
serveur. Reconnaissance vocale faster-whisper et synthèse vocale Piper, en local (option « voix » du paquet) ;
conversation et corrections par Claude Haiku, par Claude Code avec l'abonnement Claude (jeton CLAUDE_CODE_OAUTH_TOKEN)
ou, en option, par l'API Claude (clé ANTHROPIC_API_KEY).

Chaque fonction renvoie un dictionnaire avec une clé « resume » (texte prêt à afficher) ; `texte(resultat)` en fait
un texte complet pour une discussion. Une action qui écrit se fait en deux temps : `preparer_...` vérifie et dit ce
qui sera fait, sans rien écrire ni appeler, puis la fonction d'exécution agit, après confirmation. L'ouverture d'une
séance vaut accord pour ses propres écritures (conversation en cours, mesures, bilan, dans les données de l'agent).
`ErreurAnglais` est levée quand une demande est refusée ou impossible ; son message est prêt à afficher.

Exemple, dans l'agent chef :

    import agent_anglais as anglais

    anglais.configurer(valeurs_du_coffre,
                       # un espace à la fois : « commun », « emploi » (lecture seule), « anglais »
                       memoire=lambda espace: memory.recall(
                           [c for c, e in memory.CATEGORIE_ESPACE.items() if e == espace]),
                       retenir=lambda categorie, texte: memory.add(categorie, texte, source="anglais"),
                       suivre_jetons=lambda **m: llm.enregistrer_metrique(
                           m["agent"], m["modele"], m["jetons_entree"], m["jetons_sortie"],
                           m["contexte_caracteres"], m["latence_ms"]))

    print(anglais.texte(anglais.etat()))                     # jour du programme, séance du jour, compte à rebours
    demande = anglais.preparer_seance()                      # séance du jour : n'écrit rien, n'appelle rien
    print(demande["resume"])                                 # à montrer, puis attendre un « oui »
    seance = anglais.demarrer_seance(**demande["parametres"], sortie=envoyer_audio)   # phrase d'accueil dite

    # Chaque phrase de l'utilisatrice (PCM 16 bits, toute fréquence : 8 kHz en Bluetooth mains libres) :
    tour = anglais.tour_audio(seance["id"], pcm, 16000, sortie=envoyer_audio)
    # envoyer_audio({"type": "audio", "phrase": ..., "pcm": octets, "taux": 22050}) reçoit la réponse phrase par
    # phrase, dès la première ; « repeat », « slower », « pause », « resume » ne passent pas par le modèle.
    print(tour["resume"], tour["mesures"])                   # réponse du professeur, latence de chaque étape

    fin = anglais.terminer_seance(seance["id"])              # bilan ; ce qui a été dit est effacé
    print(anglais.preparer_memorisation(seance["id"])["resume"])   # rien n'est écrit
    anglais.memoriser(seance["id"])                          # après confirmation : espace « anglais » de la mémoire

    anglais.comment_dire("gestion des risques")              # hors séance, rien n'est enregistré
    anglais.diagnostic_audio(enregistrement, 8000)           # premier essai dans la voiture : que vaut le micro ?
    anglais.mesures()                                        # latence par étape, seuil de bascule conseillé
"""
from agent_anglais import affichage, audio, latence, oral, plan, stockage, synthese
from agent_anglais.audio import DetecteurParole
from agent_anglais.config import SCHEMA_CONFIGURATION, configurer
from agent_anglais import config as _config
from agent_anglais.erreurs import ErreurAnglais

preparer_seance = oral.preparer_seance
demarrer_seance = oral.demarrer_seance
tour_audio = oral.tour_audio
tour_texte = oral.tour_texte
terminer_seance = oral.terminer_seance
preparer_memorisation = oral.preparer_memorisation
memoriser = oral.memoriser
comment_dire = oral.comment_dire
texte = affichage.texte


def programme():
    """Les 28 jours du programme, avec celui d'aujourd'hui (lecture seule)."""
    donnees = stockage.lire()
    jour = oral._jour(donnees)
    jours = [dict(plan.seance_du_jour(j), aujourd_hui=(j == jour)) for j in range(1, len(plan.JOURS) + 1)]
    return {"resume": f"Programme de {len(jours)} jours ; aujourd'hui : jour {jour}.", "jour": jour, "jours": jours}


def etat():
    """Vue d'ensemble : jour du programme, séance du jour, compte à rebours, séance en cours (lecture seule)."""
    donnees = stockage.lire()
    jour = oral._jour(donnees)
    du_jour = plan.seance_du_jour(jour)
    entretien = oral._date_entretien()
    aujourd_hui = oral._maintenant().date()
    terminees = [s for s in donnees["seances"].values() if s.get("etat") == "terminee"]
    faite = any(str(s.get("debut", ""))[:10] == aujourd_hui.isoformat() for s in terminees)
    active = oral._active(donnees)
    morceaux = [f"Jour {jour}/{len(plan.JOURS)} ({du_jour['titre_semaine']}) : {du_jour['libelle']} — "
                f"« {du_jour['theme']} »" + (" (faite aujourd'hui)." if faite else ".")]
    if entretien:
        restants = (entretien - aujourd_hui).days
        morceaux.append(f"Entretien dans {restants} jour(s)." if restants >= 0 else "Date d'entretien passée.")
    else:
        morceaux.append("Date d'entretien non renseignée (ANGLAIS_DATE_ENTRETIEN).")
    if active:
        morceaux.append(f"Séance en cours : {active['id']} ({active['etat'].replace('_', ' ')}).")
    morceaux.append(f"{len(terminees)} séance(s) terminée(s).")
    manque = _config.acces_modele()
    if manque:
        morceaux.append(manque)
    return {"resume": " ".join(morceaux), "jour": jour, "seance_du_jour": du_jour, "faite_aujourd_hui": faite,
            "date_entretien": entretien.isoformat() if entretien else "", "seance_en_cours":
            oral.vue(active) if active else None, "seances_terminees": len(terminees),
            "voix_installees": synthese.voix_installees()}


def seances(limite=10):
    """Dernières séances, sans ce qui a été dit (lecture seule)."""
    try:
        limite = max(1, min(100, int(limite)))
    except (TypeError, ValueError):
        limite = 10
    liste = sorted(stockage.lire()["seances"].values(), key=lambda s: s.get("debut", ""), reverse=True)[:limite]
    return {"resume": f"{len(liste)} séance(s).", "seances": [oral.vue(s) for s in liste]}


def seance(id_seance):
    """Une séance et son bilan (lecture seule)."""
    s = stockage.lire()["seances"].get(str(id_seance or "").strip())
    if not s:
        raise ErreurAnglais("Séance introuvable.")
    return {"resume": f"Séance {s['id']} du {str(s.get('debut', ''))[:10]} ({s['libelle']}, {s['etat']}).\n"
                      + oral.texte_bilan(s.get("bilan")), "seance": oral.vue(s), "bilan": s.get("bilan") or {}}


def voix():
    """Voix proposées, installées et chargées (lecture seule, aucun chargement)."""
    installees = synthese.voix_installees()
    moteur = _config.branchement("synthetiseur")
    charges = moteur.charges() if hasattr(moteur, "charges") else []
    liste = [{"cle": cle, "libelle": v["libelle"], "modele": v["modele"], "installee": cle in installees,
              "chargee": cle in charges} for cle, v in synthese.VOIX.items()]
    return {"resume": f"{len(installees)} voix installée(s) sur {len(liste)} ; {len(charges)} chargée(s) "
                      f"(au plus {synthese.CACHE_MAX}).", "voix": liste}


def mesures():
    """Latence mesurée par étape (médiane, 90e centile), et seuil de bascule de Whisper conseillé (lecture seule)."""
    donnees = stockage.lire()
    stats = latence.statistiques(donnees["mesures"])
    principal = _config.valeur("ANGLAIS_WHISPER_MODELE") or _config.WHISPER_MODELE
    seuil = latence.seuil_conseille(donnees["mesures"], principal)
    actuel = _config.seuil_bascule_ms()
    moteur = _config.branchement("transcripteur")
    en_service = moteur.nom_modele() if hasattr(moteur, "nom_modele") else principal
    resume = (f"{stats['tours']} tour(s) mesuré(s), {stats['au_dessus_objectif']} au-dessus de l'objectif de "
              f"{_config.BUDGET_LATENCE_MS} ms. Transcription : {en_service} ; seuil de bascule "
              + (f"{actuel} ms." if actuel else "non fixé (pas de bascule)."))
    return dict(stats, resume=resume, seuil=seuil, seuil_actuel_ms=actuel, modele_transcription=en_service)


def diagnostic_audio(pcm, taux, canaux=1):
    """Analyse d'un enregistrement du micro (20 à 30 s, dans la voiture) : bande utile, niveaux, bruit, conseils.
    Rien n'est gardé."""
    try:
        return audio.diagnostic(pcm, taux, canaux)
    except ValueError as e:
        raise ErreurAnglais(f"Audio refusé : {e}.") from None


__all__ = ["DetecteurParole", "ErreurAnglais", "SCHEMA_CONFIGURATION", "comment_dire", "configurer",
           "demarrer_seance", "diagnostic_audio", "etat", "memoriser", "mesures", "preparer_memorisation",
           "preparer_seance", "programme", "seance", "seances", "terminer_seance", "texte", "tour_audio",
           "tour_texte", "voix"]
