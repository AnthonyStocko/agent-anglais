"""Séances quotidiennes : ouverture (après confirmation), tours de parole, commandes vocales, bilan, mémorisation.

Un tour : audio du micro -> prétraitement -> transcription (Whisper) -> commande vocale rapide (sans modèle) ou
réponse du modèle en flux -> découpage en phrases -> synthèse vocale de chaque phrase dès qu'elle est complète ->
`sortie(evenement)` : l'hôte (la page de l'agent chef, par exemple) reçoit l'audio de la première phrase pendant que
le modèle écrit la suite.

L'ouverture d'une séance (`demarrer_seance`, après le « oui » donné à `preparer_seance`) vaut accord pour les
écritures de cette séance, toutes dans les données de l'agent : fenêtre de conversation, mesures, bilan. Ce que
l'utilisatrice a dit est effacé à la fin de la séance ; seul le bilan reste. La mémoire de l'agent chef n'est écrite
que par `memoriser`, après `preparer_memorisation`.
"""
import datetime
import secrets
import time

from agent_anglais import audio, commandes, config, latence, modele, phrases, plan, stockage, synthese
from agent_anglais import transcription
from agent_anglais.erreurs import ErreurAnglais

ABANDON_H = 2            # une séance ouverte depuis plus longtemps est considérée comme abandonnée
PROPOS_MAX = 80          # phrases gardées pour le bilan, le temps de la séance
PAS_VITESSE = 0.15
MOTS_INCERTAINS_MAX = 5
CATEGORIE_MEMOIRE = "progres_anglais"
ESPACES_LUS = ("commun", "emploi", "anglais")
PHRASES_FIXES = {
    commandes.PAUSE: "Okay, let's take a break. Say resume when you're ready.",
    commandes.REPRENDRE: "Welcome back. Let's continue.",
    commandes.PLUS_LENT: "Sure, I'll speak more slowly.",
    commandes.PLUS_VITE: "Okay, a little faster.",
    "rien": "Sorry, I didn't catch that. Could you say it again?",
    "rien_a_repeter": "There's nothing to repeat yet.",
}
_notes_cache = {}   # notes de la mémoire par séance, en mémoire du processus seulement (jamais sur disque)


def _maintenant():
    return datetime.datetime.now().astimezone()


def _date_entretien():
    return plan.date_entretien(config.valeur("ANGLAIS_DATE_ENTRETIEN"))


def _jour(donnees):
    return plan.jour_du_programme(_maintenant().date(), donnees.get("debut_programme", ""), _date_entretien())


def vue(s):
    """Séance sans ce qui a été dit : ce qui peut être affiché."""
    return {k: s.get(k) for k in ("id", "type", "libelle", "theme", "jour", "voix", "vitesse", "duree_min", "debut",
                                  "fin", "etat", "tours", "memorise")}


def _ecoule_min(s):
    try:
        return (_maintenant() - datetime.datetime.fromisoformat(s["debut"])).total_seconds() / 60
    except (KeyError, TypeError, ValueError):
        return 0.0


def _active(donnees):
    for s in donnees["seances"].values():
        if s.get("etat") in ("en_cours", "en_pause"):
            return s
    return None


def _abandonnee(s):
    return _ecoule_min(s) > ABANDON_H * 60


def _parametres(donnees, type_seance, voix, duree_min, theme):
    jour = _jour(donnees)
    if type_seance in (None, ""):
        du_jour = plan.seance_du_jour(jour)
        type_seance, theme_defaut = du_jour["type"], du_jour["theme"]
    else:
        type_seance = str(type_seance).strip().lower()
        if type_seance not in plan.TYPES:
            raise ErreurAnglais("Type de séance inconnu : " + ", ".join(plan.TYPES) + ".")
        theme_defaut = plan.theme_par_defaut(type_seance, jour)
    theme = " ".join(str(theme or "").split())[:200] or theme_defaut
    try:
        duree = int(duree_min) if duree_min not in (None, "") else plan.DUREE_DEFAUT
    except (TypeError, ValueError):
        raise ErreurAnglais("Durée de séance illisible (en minutes).") from None
    if not plan.DUREE_MIN <= duree <= plan.DUREE_MAX:
        raise ErreurAnglais(f"Durée de séance : de {plan.DUREE_MIN} à {plan.DUREE_MAX} minutes.")
    return {"type": type_seance, "libelle": plan.TYPES[type_seance], "theme": theme, "jour": jour,
            "voix": synthese.cle_voix(voix), "vitesse": config.vitesse(), "duree_min": duree}


def _verifier_libre(donnees):
    """-> séance abandonnée à clore (ou None) ; erreur si une séance est vraiment en cours."""
    active = _active(donnees)
    if active and not _abandonnee(active):
        raise ErreurAnglais(f"Une séance est déjà en cours ({active['id']}, commencée il y a "
                            f"{int(_ecoule_min(active))} min) : termine-la avant d'en commencer une autre.")
    return active


def preparer_seance(type_seance=None, voix=None, duree_min=None, theme=None):
    """Décrit la séance qui sera ouverte, sans rien enregistrer ni appeler (à montrer avant le « oui »)."""
    donnees = stockage.lire()
    p = _parametres(donnees, type_seance, voix, duree_min, theme)
    abandonnee = _verifier_libre(donnees)
    if not config.cle_api() and config.branchement("client_llm") is None:
        raise ErreurAnglais("Clé de l'API Claude absente : renseigne ANTHROPIC_API_KEY dans la configuration de "
                            "l'agent anglais.")
    voix_libelle = synthese.VOIX[p["voix"]]["libelle"]
    resume = (f"Séance de {p['duree_min']} minutes, jour {p['jour']}/{len(plan.JOURS)} du programme : "
              f"{p['libelle']} — « {p['theme']} ». Voix {voix_libelle}, débit {p['vitesse']:g}. "
              "Commandes à la voix : repeat, slower, faster, pause, resume, how do you say…")
    if abandonnee:
        resume += f" La séance {abandonnee['id']}, laissée ouverte, sera close sans bilan."
    resume += " Rien n'est enregistré avant ta confirmation."
    return {"resume": resume, "parametres": {"type_seance": p["type"], "voix": p["voix"],
                                             "duree_min": p["duree_min"], "theme": p["theme"]}}


def demarrer_seance(type_seance=None, voix=None, duree_min=None, theme=None, sortie=None):
    """Ouvre la séance (après confirmation) et dit la phrase d'accueil du professeur."""
    with stockage.modification() as donnees:
        p = _parametres(donnees, type_seance, voix, duree_min, theme)
        abandonnee = _verifier_libre(donnees)
        if abandonnee:
            abandonnee.update({"etat": "abandonnee", "fin": _maintenant().isoformat(timespec="seconds"),
                               "historique": [], "propos": []})
            _notes_cache.pop(abandonnee["id"], None)
        if not donnees.get("debut_programme"):
            donnees["debut_programme"] = _maintenant().date().isoformat()
        identifiant = secrets.token_hex(4)
        while identifiant in donnees["seances"]:
            identifiant = secrets.token_hex(4)
        s = dict(p, id=identifiant, debut=_maintenant().isoformat(timespec="seconds"), fin="", etat="en_cours",
                 tours=0, memorise="", historique=[], propos=[], derniere_reponse="", bilan={})
        donnees["seances"][identifiant] = s
    debut = time.monotonic()
    mesure = {"date": latence.maintenant(), "seance": identifiant, "type": "accueil"}
    try:
        reponse, _ = _repondre(identifiant, None, [], sortie, mesure, debut, ouverture=True)
    except ErreurAnglais as e:
        return {"resume": f"Séance {identifiant} ouverte. {e}", "id": identifiant, "erreur": str(e),
                "seance": vue(s)}
    return {"resume": reponse, "id": identifiant, "seance": vue(dict(s, tours=0))}


def _seance_ouverte(id_seance):
    s = stockage.lire()["seances"].get(str(id_seance or "").strip())
    if not s:
        raise ErreurAnglais("Séance introuvable.")
    if s.get("etat") not in ("en_cours", "en_pause"):
        raise ErreurAnglais("Cette séance est terminée : commences-en une nouvelle.")
    return s


# ---------- mémoire de l'agent chef (lecture) ----------

def _textes(souvenirs):
    textes = []
    for item in list(souvenirs or [])[:30]:
        if isinstance(item, dict):
            item = item.get("contenu") or item.get("content") or item.get("texte") or ""
        texte = " ".join(str(item or "").split())[:400]
        if texte:
            textes.append(texte)
    return textes


def _notes(id_seance):
    """Profil (commun), notes d'agent-emploi (lecture seule) et progrès (anglais), lus une fois par séance."""
    if id_seance in _notes_cache:
        return _notes_cache[id_seance]
    lire = config.branchement("memoire")
    notes = {}
    for espace in ESPACES_LUS:
        try:
            notes[espace] = _textes(lire(espace)) if lire else []
        except Exception as e:   # la séance continue sans la mémoire
            print(f"Agent anglais : mémoire « {espace} » illisible ({type(e).__name__})", flush=True)
            notes[espace] = []
    _notes_cache[id_seance] = notes
    return notes


# ---------- un tour de parole ----------

def _emettre(sortie, phrase, morceaux):
    for octets, taux in morceaux:
        sortie({"type": "audio", "phrase": phrase, "pcm": octets, "taux": taux})


def _dire(phrase, s, sortie, mesure, t_debut, debut_llm=None):
    """Synthèse d'une phrase et envoi ; la première phrase fixe les mesures de latence."""
    premiere = "total_ms" not in mesure
    if premiere and debut_llm is not None:
        mesure["premiere_phrase_ms"] = int((time.monotonic() - debut_llm) * 1000)
    if sortie is None:   # pas d'audio demandé (essai en texte) : la latence s'arrête à la première phrase
        if premiere:
            mesure["total_ms"] = mesure.get("vad_ms", 0) + int((time.monotonic() - t_debut) * 1000)
        return
    debut = time.monotonic()
    morceaux = synthese.synthetiser(phrase, voix=s["voix"], vitesse=s["vitesse"])
    if premiere:
        mesure["tts_premiere_phrase_ms"] = int((time.monotonic() - debut) * 1000)
        mesure["total_ms"] = mesure.get("vad_ms", 0) + int((time.monotonic() - t_debut) * 1000)
    _emettre(sortie, phrase, morceaux)


def _dire_texte(texte, s, sortie, mesure, t_debut):
    """Texte fixe (commande) : découpé en phrases pour que la première parte vite."""
    d = phrases.Decoupeur()
    for phrase in d.ajouter(texte + " ") + d.terminer():
        _dire(phrase, s, sortie, mesure, t_debut)


def _fenetre(historique):
    historique = historique[-2 * config.fenetre_echanges():]
    while historique and historique[0].get("role") != "user":
        historique = historique[1:]
    return historique


def _incertains(mots):
    seuil = config.CONFIANCE_MOT_MIN
    liste = []
    for m in mots or []:
        mot = str(m.get("mot", "")).strip(" .,!?;:\"'")
        if mot and float(m.get("confiance", 1)) < seuil and mot.lower() not in (x.lower() for x in liste):
            liste.append(mot)
    return liste[:MOTS_INCERTAINS_MAX]


def _repondre(id_seance, texte, mots, sortie, mesure, t_debut, ouverture=False):
    """Réponse du modèle en flux, dite phrase par phrase ; la conversation est mise à jour à la fin."""
    s = _seance_ouverte(id_seance)
    temps_ecoule = _ecoule_min(s) >= s["duree_min"]
    notes = _notes(id_seance)
    systeme = plan.consigne_systeme(s["type"], s["theme"], notes["commun"], notes["emploi"], notes["anglais"],
                                         temps_ecoule=temps_ecoule, ouverture=ouverture)
    incertains = _incertains(mots)
    if ouverture:
        message = "(I'm ready, let's start.)"
    else:
        message = texte + (f"\n(Speech recognition was unsure of: {', '.join(incertains)}.)" if incertains else "")
    messages = _fenetre(s["historique"]) + [{"role": "user", "content": message}]
    decoupeur, morceaux = phrases.Decoupeur(), []
    debut_llm = time.monotonic()
    for morceau in modele.flux(systeme, messages, mesure):
        morceaux.append(morceau)
        for phrase in decoupeur.ajouter(morceau):
            _dire(phrase, s, sortie, mesure, t_debut, debut_llm)
    for phrase in decoupeur.terminer():
        _dire(phrase, s, sortie, mesure, t_debut, debut_llm)
    reponse = "".join(morceaux).strip()
    if not reponse:
        raise ErreurAnglais("Le modèle n'a rien répondu : réessaie.")
    with stockage.modification() as donnees:
        courante = donnees["seances"].get(id_seance)
        if courante and courante.get("etat") in ("en_cours", "en_pause"):
            courante["historique"] = _fenetre(courante["historique"] + [
                {"role": "user", "content": message}, {"role": "assistant", "content": reponse}])
            if not ouverture:
                courante["propos"] = (courante["propos"] + [{"texte": texte[:500], "incertains": incertains}]
                                      )[-PROPOS_MAX:]
                courante["tours"] = int(courante.get("tours", 0)) + 1
            courante["derniere_reponse"] = reponse
        donnees["mesures"].append(mesure)
    latence.journaliser(mesure)
    return reponse, temps_ecoule


def _comment_dire(expression, voix, vitesse, sortie, mesure, t_debut):
    """« How do you say… » : question au modèle hors du contexte de la séance (historique non touché)."""
    expression = " ".join(str(expression or "").split())[:300]
    if not expression:
        raise ErreurAnglais("Dis ce que tu veux traduire : « how do you say … ».")
    expression = expression.replace("<<<", "« ").replace(">>>", " »")
    messages = [{"role": "user", "content": f"How do I say this in English?\n<<<DATA\n{expression}\nDATA>>>"}]
    s = {"voix": voix, "vitesse": vitesse}
    decoupeur, morceaux = phrases.Decoupeur(), []
    debut_llm = time.monotonic()
    for morceau in modele.flux(plan.CONSIGNE_COMMENT_DIRE, messages, mesure, max_tokens=600):
        morceaux.append(morceau)
        for phrase in decoupeur.ajouter(morceau):
            _dire(phrase, s, sortie, mesure, t_debut, debut_llm)
    for phrase in decoupeur.terminer():
        _dire(phrase, s, sortie, mesure, t_debut, debut_llm)
    reponse = "".join(morceaux).strip()
    if not reponse:
        raise ErreurAnglais("Le modèle n'a rien répondu : réessaie.")
    return reponse


def comment_dire(expression, voix=None, vitesse=None, sortie=None):
    """« Comment dit-on … en anglais ? », hors séance : rien n'est enregistré."""
    debut = time.monotonic()
    mesure = {"date": latence.maintenant(), "type": "comment_dire"}
    reponse = _comment_dire(expression, synthese.cle_voix(voix),
                            synthese.borner_vitesse(config.vitesse() if vitesse is None else vitesse),
                            sortie, mesure, debut)
    latence.journaliser(mesure)
    return {"resume": reponse, "mesures": mesure}


def _commande(s, commande, sortie, mesure, t_debut):
    """Commande vocale : réponse fixe, sans modèle (sauf « how do you say »), hors de l'historique."""
    nom = commande["commande"]
    changements, texte = {}, ""
    if nom == commandes.TRADUIRE:
        texte = _comment_dire(commande.get("expression"), s["voix"], s["vitesse"], sortie, mesure, t_debut)
        changements["derniere_reponse"] = texte
    elif nom == commandes.PAUSE:
        changements["etat"] = "en_pause"
        texte = PHRASES_FIXES[nom]
    elif nom == commandes.REPRENDRE:
        changements["etat"] = "en_cours"
        texte = (PHRASES_FIXES[nom] if s["etat"] == "en_pause" else "") + " " + s.get("derniere_reponse", "")
    elif nom == commandes.REPETER:
        texte = s.get("derniere_reponse") or PHRASES_FIXES["rien_a_repeter"]
    elif nom in (commandes.PLUS_LENT, commandes.PLUS_VITE):
        pas = PAS_VITESSE if nom == commandes.PLUS_LENT else -PAS_VITESSE
        s = dict(s, vitesse=synthese.borner_vitesse(s["vitesse"] + pas))
        changements["vitesse"] = s["vitesse"]
        texte = PHRASES_FIXES[nom]
        if nom == commandes.PLUS_LENT and s.get("derniere_reponse"):
            texte += " " + s["derniere_reponse"]
    texte = texte.strip()
    if nom != commandes.TRADUIRE:
        _dire_texte(texte, s, sortie, mesure, t_debut)
    with stockage.modification() as donnees:
        courante = donnees["seances"].get(s["id"])
        if courante and courante.get("etat") in ("en_cours", "en_pause"):
            courante.update(changements)
        donnees["mesures"].append(mesure)
    latence.journaliser(mesure)
    return texte, dict(s, **changements)


def _traiter(s, texte, mots, sortie, mesure, t_debut, extra):
    texte = " ".join(str(texte or "").split())
    base = dict(extra, id=s["id"], transcription=texte)
    if not texte:
        if s["etat"] == "en_pause":
            return dict(base, resume="", ignore=True, etat="en_pause")
        mesure["type"] = "rien"
        _dire_texte(PHRASES_FIXES["rien"], s, sortie, mesure, t_debut)
        latence.journaliser(mesure)
        return dict(base, resume=PHRASES_FIXES["rien"], rien_entendu=True, etat=s["etat"], mesures=mesure)
    commande = commandes.reconnaitre(texte)
    if s["etat"] == "en_pause" and (not commande or commande["commande"] != commandes.REPRENDRE):
        return dict(base, resume="", ignore=True, etat="en_pause")
    if commande:
        mesure["type"] = "commande"
        reponse, s = _commande(s, commande, sortie, mesure, t_debut)
        return dict(base, resume=reponse, commande=commande["commande"], etat=s["etat"], vitesse=s["vitesse"],
                    mesures=mesure)
    reponse, fin = _repondre(s["id"], texte, mots, sortie, mesure, t_debut)
    return dict(base, resume=reponse, mots_incertains=_incertains(mots), fin_proposee=fin, etat=s["etat"],
                mesures=mesure)


def tour_audio(id_seance, pcm, taux, canaux=1, vad_ms=None, sortie=None):
    """Une phrase dite par l'utilisatrice (PCM 16 bits, toute fréquence) -> réponse du professeur.

    `vad_ms` : attente entre la fin de sa parole et l'envoi, si l'hôte l'a mesurée (sinon : silence final de
    l'audio). `sortie(evenement)` reçoit l'audio de la réponse phrase par phrase :
    {"type": "audio", "phrase", "pcm", "taux"}."""
    t_debut = time.monotonic()
    s = _seance_ouverte(id_seance)
    try:
        pcm16, infos = audio.pretraiter(pcm, taux, canaux)
    except ValueError as e:
        raise ErreurAnglais(f"Audio refusé : {e}.") from None
    mesure = {"date": latence.maintenant(), "seance": s["id"], "type": "tour",
              "pretraitement_ms": int((time.monotonic() - t_debut) * 1000), "duree_audio_s": infos["duree_s"],
              "taux_micro": infos["taux_origine"]}
    mesure["vad_ms"] = int(vad_ms) if vad_ms is not None else audio.silence_final_ms(pcm16)
    if infos["duree_s"] < 0.2:
        return _traiter(s, "", [], sortie, mesure, t_debut, {"audio": infos})
    resultat = transcription.moteur().transcrire(pcm16)
    mesure["transcription_ms"] = int(resultat["duree_ms"])
    mesure["whisper"] = resultat["modele"]
    extra = {"audio": infos, "mots": resultat["mots"], "modele_transcription": resultat["modele"],
             "bascule": bool(resultat.get("bascule"))}
    return _traiter(s, resultat["texte"], resultat["mots"], sortie, mesure, t_debut, extra)


def tour_texte(id_seance, texte, sortie=None):
    """Même tour, à partir d'un texte (essai depuis la discussion, ou hôte qui transcrit lui-même)."""
    t_debut = time.monotonic()
    s = _seance_ouverte(id_seance)
    mesure = {"date": latence.maintenant(), "seance": s["id"], "type": "tour"}
    return _traiter(s, str(texte or "")[:1000], [], sortie, mesure, t_debut, {})


# ---------- fin de séance, bilan, mémorisation ----------

def _liste(valeur, maximum, longueur=200):
    if not isinstance(valeur, list):
        return []
    return [" ".join(str(v).split())[:longueur] for v in valeur if str(v or "").strip()][:maximum]


def _normaliser_bilan(brut):
    erreurs = []
    for e in brut.get("erreurs") if isinstance(brut.get("erreurs"), list) else []:
        if isinstance(e, dict) and str(e.get("correct") or "").strip():
            erreurs.append({k: " ".join(str(e.get(k) or "").split())[:200] for k in ("dit", "correct", "explication")})
    return {"points_forts": _liste(brut.get("points_forts"), 3), "erreurs": erreurs[:5],
            "vocabulaire": _liste(brut.get("vocabulaire"), 8, 80), "prononciation": _liste(brut.get("prononciation"), 3),
            "conseil": " ".join(str(brut.get("conseil") or "").split())[:300]}


def texte_bilan(bilan):
    if not bilan or not any(bilan.values()):
        return "Pas de bilan : rien n'a été dit pendant la séance."
    lignes = []
    if bilan.get("points_forts"):
        lignes.append("Points forts : " + " ; ".join(bilan["points_forts"]) + ".")
    for e in bilan.get("erreurs") or []:
        lignes.append(f"• « {e['dit']} » → « {e['correct']} »" + (f" ({e['explication']})" if e.get("explication")
                                                                   else ""))
    if bilan.get("vocabulaire"):
        lignes.append("Vocabulaire : " + ", ".join(bilan["vocabulaire"]) + ".")
    if bilan.get("prononciation"):
        lignes.append("Prononciation : " + " ; ".join(bilan["prononciation"]) + ".")
    if bilan.get("conseil"):
        lignes.append("Conseil pour demain : " + bilan["conseil"])
    return "\n".join(lignes)


def terminer_seance(id_seance):
    """Clôt la séance : bilan par le modèle, puis effacement de ce qui a été dit. Relancer rend le même bilan."""
    s = stockage.lire()["seances"].get(str(id_seance or "").strip())
    if not s:
        raise ErreurAnglais("Séance introuvable.")
    if s.get("etat") not in ("en_cours", "en_pause"):
        return {"resume": f"Séance {s['id']} déjà terminée. " + texte_bilan(s.get("bilan")), "bilan": s.get("bilan"),
                "seance": vue(s)}
    bilan = {}
    if s.get("propos"):
        lignes = []
        for p in s["propos"]:
            note = f" [unsure words: {', '.join(p['incertains'])}]" if p.get("incertains") else ""
            lignes.append("- " + p["texte"].replace("<<<", "« ").replace(">>>", " »") + note)
        contenu = (f"Session type: {s['libelle']}; theme: {s['theme']}.\n<<<DATA\n" + "\n".join(lignes)
                   + "\nDATA>>>")
        try:
            bilan = _normaliser_bilan(modele.demander_json(plan.CONSIGNE_BILAN,
                                                           [{"role": "user", "content": contenu}]))
        except ErreurAnglais as e:
            raise ErreurAnglais(f"Bilan impossible pour l'instant ({e}) La séance reste ouverte : réessaie de la "
                                "terminer.") from None
    with stockage.modification() as donnees:
        courante = donnees["seances"][s["id"]]
        courante.update({"etat": "terminee", "fin": _maintenant().isoformat(timespec="seconds"), "bilan": bilan,
                         "historique": [], "propos": [], "derniere_reponse": ""})
        s = dict(courante)
    _notes_cache.pop(s["id"], None)
    return {"resume": f"Séance terminée ({s['tours']} échange(s)).\n" + texte_bilan(bilan), "bilan": bilan,
            "seance": vue(s)}


def _souvenirs(s):
    bilan, date = s.get("bilan") or {}, str(s.get("debut", ""))[:10]
    souvenirs = []
    corrects = [e["correct"] for e in bilan.get("erreurs") or [] if e.get("correct")]
    if corrects:
        souvenirs.append(f"Anglais oral, formulations à retenir (séance du {date}) : " + " ; ".join(corrects))
    if bilan.get("vocabulaire"):
        souvenirs.append(f"Anglais oral, vocabulaire travaillé le {date} ({s.get('theme', '')}) : "
                         + ", ".join(bilan["vocabulaire"]))
    if bilan.get("prononciation"):
        souvenirs.append(f"Anglais oral, prononciation à travailler (séance du {date}) : "
                         + " ; ".join(bilan["prononciation"]))
    return [x[:500] for x in souvenirs]


def _a_memoriser(id_seance):
    s = stockage.lire()["seances"].get(str(id_seance or "").strip())
    if not s:
        raise ErreurAnglais("Séance introuvable.")
    if s.get("etat") != "terminee":
        raise ErreurAnglais("Termine d'abord la séance : le bilan sert à la mémoire.")
    if s.get("memorise"):
        raise ErreurAnglais(f"Le bilan de cette séance est déjà retenu (le {s['memorise'][:10]}).")
    if config.branchement("retenir") is None:
        raise ErreurAnglais("La mémoire de l'agent chef n'est pas branchée sur l'agent anglais.")
    souvenirs = _souvenirs(s)[int(s.get("memorise_partiel") or 0):]
    if not souvenirs:
        raise ErreurAnglais("Rien à retenir de cette séance.")
    return s, souvenirs


def preparer_memorisation(id_seance):
    """Ce qui serait retenu dans l'espace « anglais » de la mémoire, sans rien écrire."""
    _, souvenirs = _a_memoriser(id_seance)
    return {"resume": "Je retiendrai dans l'espace « anglais » de la mémoire :\n" + "\n".join(f"• {x}" for x in souvenirs),
            "souvenirs": souvenirs}


def memoriser(id_seance):
    """Écrit le bilan dans l'espace « anglais » de la mémoire de l'agent chef (après confirmation)."""
    s, souvenirs = _a_memoriser(id_seance)
    retenir, ecrits = config.branchement("retenir"), 0
    try:
        for texte in souvenirs:
            retenir(CATEGORIE_MEMOIRE, texte)
            ecrits += 1
    except Exception as e:
        print(f"Agent anglais : écriture en mémoire refusée ({type(e).__name__})", flush=True)
    with stockage.modification() as donnees:
        courante = donnees["seances"][s["id"]]
        if ecrits == len(souvenirs):
            courante["memorise"], courante["memorise_partiel"] = _maintenant().isoformat(timespec="seconds"), 0
        else:
            courante["memorise_partiel"] = int(courante.get("memorise_partiel") or 0) + ecrits
    if ecrits < len(souvenirs):
        raise ErreurAnglais(f"La mémoire de l'agent chef a refusé l'écriture ({ecrits}/{len(souvenirs)} retenu(s)) : "
                            "réessaie plus tard.")
    return {"resume": f"{ecrits} point(s) retenu(s) dans l'espace « anglais » de la mémoire.", "souvenirs": souvenirs}
