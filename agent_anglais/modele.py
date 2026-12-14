"""Modèle de conversation et de correction : Claude Haiku, par l'API Claude (SDK officiel `anthropic`).

La clé (ANTHROPIC_API_KEY) vient de la configuration chiffrée gérée par l'agent chef. Chaque appel est rapporté à
l'agent chef (`suivre_jetons`) : jetons, taille du contexte, latence, jamais de contenu. Le texte d'une erreur de
l'API n'est jamais montré ni journalisé (seulement son type).
"""
import json
import re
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


def flux(systeme, messages, mesure, max_tokens=600):
    """Texte de la réponse au fil de l'eau. `mesure["llm_premier_jeton_ms"]` est rempli au premier morceau."""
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
