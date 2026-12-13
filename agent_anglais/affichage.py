"""Mise en texte des résultats, prête à afficher dans une discussion."""


def texte(resultat):
    """Texte prêt à afficher pour tout résultat de l'agent (dictionnaire avec une clé « resume »)."""
    if not isinstance(resultat, dict):
        return str(resultat or "")
    parties = [str(resultat.get("resume") or "")]
    for j in resultat.get("jours") or []:
        parties.append(f"{'→' if j.get('aujourd_hui') else '•'} Jour {j['jour']} ({j['libelle']}) : {j['theme']}")
    for s in resultat.get("seances") or []:
        parties.append(f"• [{s['id']}] {str(s.get('debut', ''))[:16].replace('T', ' ')} — {s['libelle']} — "
                       f"{s['theme']} — {s.get('tours', 0)} échange(s) — {s['etat']}")
    for e in resultat.get("etapes") or []:
        parties.append(f"• {e['libelle']} : médiane {e['mediane_ms']} ms, 90e centile {e['p90_ms']} ms "
                       f"({e['nombre']} mesure(s))")
    if resultat.get("seuil"):
        parties.append(resultat["seuil"]["texte"])
    for v in resultat.get("voix") or []:
        parties.append(f"• {v['cle']} : voix {v['libelle']} ({v['modele']})"
                       + ("" if v.get("installee") else " — non installée"))
    for c in resultat.get("conseils") or []:
        parties.append(f"• {c}")
    return "\n".join(p for p in parties if p)
