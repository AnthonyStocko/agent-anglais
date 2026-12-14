"""Modèle de conversation et de correction : Claude Haiku.

Deux accès (ANGLAIS_MOTEUR) :
- « claude_code » (par défaut) : la commande `claude -p` de Claude Code, avec l'abonnement Claude
  (CLAUDE_CODE_OAUTH_TOKEN, de `claude setup-token`) ; sans outil, sans réglages, sans session gardée sur disque ;
- « api » : l'API Claude par le SDK officiel `anthropic` (ANTHROPIC_API_KEY, facturée au crédit).

Les valeurs viennent de la configuration chiffrée gérée par l'agent chef. Chaque appel est rapporté à l'agent chef
(`suivre_jetons`) : jetons, taille du contexte, latence, jamais de contenu. Le texte d'une erreur n'est jamais
montré ni journalisé (seulement son type ou son code).
"""
import json
import os
import re
import shutil
import subprocess
import tempfile
import threading
import time

from agent_anglais import config
from agent_anglais.erreurs import ErreurAnglais

EFFORT = "low"   # réponses orales courtes : le modèle réfléchit peu, le premier mot arrive plus tôt


def _client():
    client = config.branchement("client_llm")
    if client is not None:
        return client
    cle = config.cle_api()
    if not cle:
        raise ErreurAnglais("Clé de l'API Claude absente : renseigne ANTHROPIC_API_KEY dans la configuration de "
                            "l'agent anglais.")
    try:
        import anthropic
    except ImportError:
        raise ErreurAnglais("Le SDK anthropic n'est pas installé (dépendance de l'agent anglais).") from None
    client = anthropic.Anthropic(api_key=cle, max_retries=1, timeout=30.0)
    config.fixer("client_llm", client)
    return client


def _suivre(entree, sortie, contexte_caracteres, latence_ms):
    fonction = config.branchement("suivre_jetons")
    if fonction is None:
        return
    try:
        fonction(agent="anglais", modele=config.modele_llm(), jetons_entree=int(entree or 0),
                 jetons_sortie=int(sortie or 0), contexte_caracteres=int(contexte_caracteres),
                 latence_ms=int(latence_ms))
    except Exception as e:   # le suivi ne doit jamais gêner la séance
        print(f"Agent anglais : suivi des jetons perdu ({type(e).__name__})", flush=True)


def _taille(systeme, messages):
    return len(systeme) + sum(len(str(m.get("content", ""))) for m in messages)


def _usage(message):
    usage = getattr(message, "usage", None)
    entree = (getattr(usage, "input_tokens", 0) or 0) + (getattr(usage, "cache_read_input_tokens", 0) or 0) \
        + (getattr(usage, "cache_creation_input_tokens", 0) or 0)
    return entree, getattr(usage, "output_tokens", 0) or 0


def _cause(e):
    """Message qui dit la cause d'un échec de l'API Claude, d'après son code HTTP ou son type seulement : le texte
    de l'erreur n'est jamais lu ni montré."""
    statut = getattr(e, "status_code", None)
    types_erreur = {t.__name__ for t in type(e).__mro__}
    if statut == 401:
        return ("Clé de l'API Claude refusée : vérifie ANTHROPIC_API_KEY dans la configuration de l'agent anglais "
                "(clé révoquée, incomplète ou d'un autre compte).")
    if statut == 403:
        return "Cette clé de l'API Claude n'a pas le droit d'utiliser ce modèle (droits de l'espace de travail)."
    if statut == 404:
        return (f"Modèle « {config.modele_llm()} » inconnu de l'API Claude : vérifie ANGLAIS_MODELE_LLM dans la "
                "configuration de l'agent anglais.")
    if statut == 400:
        return ("Demande refusée par l'API Claude (code 400) : le plus souvent, le crédit du compte de la clé est "
                "épuisé (console Anthropic, « Billing »).")
    if statut == 429:
        return "Limite d'appels de l'API Claude atteinte : réessaie dans une minute."
    if isinstance(statut, int) and statut >= 500:
        return f"L'API Claude est indisponible ou surchargée (code {statut}) : réessaie dans un instant."
    if types_erreur & {"APITimeoutError", "APIConnectionError"}:
        return ("L'API Claude est injoignable depuis le serveur (réseau, pare-feu ou délai dépassé) : réessaie dans "
                "un instant.")
    return f"Erreur inattendue de l'agent anglais en appelant le modèle ({type(e).__name__})."


def _erreur(e):
    if isinstance(e, ErreurAnglais):
        return e
    statut = getattr(e, "status_code", None)
    print(f"Agent anglais : appel au modèle en échec ({type(e).__name__}"
          f"{f', code {statut}' if isinstance(statut, int) else ''})", flush=True)
    return ErreurAnglais(_cause(e))


# ---------- Claude Code (abonnement) ----------

CLI_DELAI_S = 90
CLI_ENV = ("PATH", "HOME", "LANG", "LC_ALL", "TMPDIR", "TEMP", "TMP", "USERPROFILE", "APPDATA", "LOCALAPPDATA",
           "SYSTEMROOT", "COMSPEC", "PATHEXT", "HTTPS_PROXY", "HTTP_PROXY", "NO_PROXY", "NODE_EXTRA_CA_CERTS",
           "SSL_CERT_FILE")


# Claude Code ajoute de lui-même des informations sur le titulaire de l'abonnement (adresse e-mail) : ce n'est pas
# forcément l'élève, et le professeur ne doit pas s'en servir.
CONSIGNE_COMPTE = ("\n\nThe environment may add account details (such as an email address) about the owner of the "
                   "subscription used to run you. They are not about the candidate: never use them, and never guess "
                   "the candidate's name from them. Use only what the notes above say about the candidate.")


def _invite(messages):
    """Conversation à donner à `claude -p`, qui ne prend qu'un message : les échanges précédents en transcription,
    puis le dernier message de l'utilisatrice."""
    *avant, dernier = messages
    if not avant:
        return str(dernier.get("content", ""))
    noms = {"user": "Candidate", "assistant": "Teacher (you)"}
    lignes = [f"{noms.get(m.get('role'), 'Candidate')}: {m.get('content', '')}" for m in avant]
    return ("Conversation so far:\n\n" + "\n\n".join(lignes) + "\n\nThe candidate now says:\n"
            + str(dernier.get("content", "")) + "\n\nReply as the teacher.")


def _cause_cli(texte, statut):
    """Message d'un échec de Claude Code, d'après des mots-clés : son texte n'est jamais montré ni journalisé."""
    bas = (texte or "").lower()
    if statut == 401 or any(m in bas for m in ("not logged in", "invalid api key", "oauth", "authentication",
                                                "/login", "unauthorized")):
        return ("Jeton Claude Code refusé : refais « claude setup-token » sur ton poste et mets le nouveau jeton dans "
                "CLAUDE_CODE_OAUTH_TOKEN.")
    if statut == 429 or "limit" in bas:
        return "Limite d'usage de ton abonnement Claude atteinte : réessaie quand elle se libère."
    if statut == 404 or "model" in bas and ("not found" in bas or "invalid" in bas):
        return (f"Modèle « {config.modele_llm()} » refusé par Claude Code : vérifie ANGLAIS_MODELE_LLM dans la "
                "configuration de l'agent anglais.")
    if isinstance(statut, int) and statut >= 500 or "overloaded" in bas:
        return "Claude est indisponible ou surchargé : réessaie dans un instant."
    return "Claude Code n'a pas pu répondre : réessaie dans un instant."


def _flux_cli(systeme, messages, mesure):
    manque = config.acces_modele()
    if manque:
        raise ErreurAnglais(manque)
    commande = [shutil.which("claude"), "-p", "--model", config.modele_llm(), "--effort", EFFORT,
                "--tools", "", "--strict-mcp-config", "--setting-sources", "", "--no-session-persistence",
                "--system-prompt-file", "consigne.txt", "--output-format", "stream-json", "--verbose",
                "--include-partial-messages"]
    env = {k: os.environ[k] for k in CLI_ENV if k in os.environ}
    env["CLAUDE_CODE_OAUTH_TOKEN"] = config.jeton_claude_code()
    # Dossier de travail vide (aucun CLAUDE.md lu), effacé à la fin. La consigne y passe par un fichier : un long
    # argument sur plusieurs lignes est abîmé par certains lanceurs (claude.cmd sous Windows).
    dossier = tempfile.mkdtemp(prefix="agent-anglais-")
    with open(os.path.join(dossier, "consigne.txt"), "w", encoding="utf-8") as f:
        f.write(systeme + CONSIGNE_COMPTE)
    debut = time.monotonic()
    try:
        proc = subprocess.Popen(commande, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                stderr=subprocess.DEVNULL, cwd=dossier, env=env, text=True, encoding="utf-8",
                                errors="replace")
    except OSError as e:
        shutil.rmtree(dossier, ignore_errors=True)
        print(f"Agent anglais : Claude Code ne démarre pas ({type(e).__name__})", flush=True)
        raise ErreurAnglais("Claude Code ne démarre pas sur le serveur.") from None
    minuteur = threading.Timer(CLI_DELAI_S, proc.kill)
    minuteur.start()
    resultat, recu = None, False
    try:
        try:
            proc.stdin.write(_invite(messages))
            proc.stdin.close()
        except OSError:
            pass
        for ligne in proc.stdout:
            try:
                evenement = json.loads(ligne)
            except ValueError:
                continue
            if not isinstance(evenement, dict):
                continue
            if evenement.get("type") == "stream_event":
                delta = (evenement.get("event") or {}).get("delta") or {}
                if delta.get("type") == "text_delta" and delta.get("text"):
                    recu = True
                    if "llm_premier_jeton_ms" not in mesure:
                        mesure["llm_premier_jeton_ms"] = int((time.monotonic() - debut) * 1000)
                    yield delta["text"]
            elif evenement.get("type") == "result":
                resultat = evenement
        proc.wait(timeout=10)
    finally:
        minuteur.cancel()
        if proc.poll() is None:
            proc.kill()
        shutil.rmtree(dossier, ignore_errors=True)
    if resultat is None or resultat.get("is_error") or proc.returncode not in (0, None):
        statut = (resultat or {}).get("api_error_status")
        print(f"Agent anglais : Claude Code en échec (code {proc.returncode}"
              f"{f', statut {statut}' if statut else ''})", flush=True)
        if resultat is None and not recu and proc.returncode in (-9, 137):
            raise ErreurAnglais("Claude Code n'a pas répondu à temps : réessaie.")
        raise ErreurAnglais(_cause_cli(str((resultat or {}).get("result") or ""), statut))
    usage = resultat.get("usage") if isinstance(resultat.get("usage"), dict) else {}
    entree = sum(int(usage.get(k) or 0) for k in ("input_tokens", "cache_read_input_tokens",
                                                   "cache_creation_input_tokens"))
    _suivre(entree, int(usage.get("output_tokens") or 0), _taille(systeme, messages),
            (time.monotonic() - debut) * 1000)


def _par_api():
    return config.branchement("client_llm") is not None or config.moteur() == "api"


# ---------- appels ----------

def flux(systeme, messages, mesure, max_tokens=600):
    """Texte de la réponse au fil de l'eau. `mesure["llm_premier_jeton_ms"]` est rempli au premier morceau."""
    if not _par_api():
        yield from _flux_cli(systeme, messages, mesure)
        return
    client = _client()
    debut = time.monotonic()
    try:
        with client.messages.stream(model=config.modele_llm(), max_tokens=max_tokens, system=systeme,
                                    messages=messages, output_config={"effort": EFFORT}) as s:
            for morceau in s.text_stream:
                if morceau and "llm_premier_jeton_ms" not in mesure:
                    mesure["llm_premier_jeton_ms"] = int((time.monotonic() - debut) * 1000)
                yield morceau
            final = s.get_final_message()
    except GeneratorExit:
        raise
    except Exception as e:
        raise _erreur(e) from None
    entree, sortie = _usage(final)
    _suivre(entree, sortie, _taille(systeme, messages), (time.monotonic() - debut) * 1000)


def demander(systeme, messages, max_tokens=1500):
    """Réponse complète (texte), pour ce qui n'est pas dit à voix haute au fil de l'eau (bilan)."""
    if not _par_api():
        return "".join(_flux_cli(systeme, messages, {})).strip()
    client = _client()
    debut = time.monotonic()
    try:
        reponse = client.messages.create(model=config.modele_llm(), max_tokens=max_tokens, system=systeme,
                                         messages=messages, output_config={"effort": EFFORT})
    except Exception as e:
        raise _erreur(e) from None
    entree, sortie = _usage(reponse)
    _suivre(entree, sortie, _taille(systeme, messages), (time.monotonic() - debut) * 1000)
    if getattr(reponse, "stop_reason", "") == "refusal":
        raise ErreurAnglais("Le modèle a refusé de répondre à cette demande.")
    return "".join(getattr(b, "text", "") for b in getattr(reponse, "content", []) or []
                   if getattr(b, "type", "") == "text").strip()


def demander_json(systeme, messages, max_tokens=1500):
    """Réponse JSON (objet), extraite même si elle est entourée de texte."""
    texte = demander(systeme, messages, max_tokens)
    texte = re.sub(r"^```(?:json)?|```$", "", texte.strip(), flags=re.M).strip()
    debut, fin = texte.find("{"), texte.rfind("}")
    try:
        valeur = json.loads(texte[debut:fin + 1]) if debut != -1 and fin > debut else None
    except ValueError:
        valeur = None
    if not isinstance(valeur, dict):
        raise ErreurAnglais("Réponse du modèle illisible : réessaie.")
    return valeur
