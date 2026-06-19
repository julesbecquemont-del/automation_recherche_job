"""Classement des offres pour l'affichage (étape 4e).

`get_ranked_offers()` retourne les offres actives regroupées par statut :
- ranked  : non votées, jugées, triées par llm_score décroissant
- liked   : offres likées (épinglées en haut)
- applied : offres candidatées (vue dédiée)
- Les dislikées sont exclues de toutes les vues.
"""
from __future__ import annotations

from ingestion.db import get_client


def get_ranked_offers() -> dict:
    """Retourne les offres actives regroupées par statut utilisateur.

    Structure :
    {
        "ranked"  : [offer, ...],   # non votées, jugées, triées llm_score desc
        "liked"   : [offer, ...],   # likées (épinglées)
        "applied" : [offer, ...],   # candidatées (vue dédiée)
        "unjudged": int,            # nb d'offres actives sans llm_score et sans feedback
    }
    """
    client = get_client()

    # Dernier feedback par offre (like/dislike/applied) — un seul event par offre.
    fb_rows = (
        client.table("feedback")
        .select("offer_id,event,created_at")
        .order("created_at", desc=True)
        .execute()
        .data
    )
    # On garde le feedback le plus récent par offre.
    last_event: dict[str, str] = {}
    for row in fb_rows:
        oid = row["offer_id"]
        if oid not in last_event:
            last_event[oid] = row["event"]

    # Toutes les offres actives.
    offers = (
        client.table("offers")
        .select("id,title,company,location,url,category,llm_score,llm_note,"
                "source_name,source_type,date_posted,seen_on,remote,contract_type")
        .eq("status", "active")
        .execute()
        .data
    )

    liked: list[dict] = []
    applied: list[dict] = []
    ranked: list[dict] = []
    unjudged = 0

    for o in offers:
        oid = o["id"]
        event = last_event.get(oid)

        if event == "dislike":
            continue
        elif event == "like":
            liked.append(o)
        elif event == "applied":
            applied.append(o)
        else:
            # Aucun feedback.
            if o.get("llm_score") is not None:
                ranked.append(o)
            else:
                unjudged += 1

    ranked.sort(key=lambda o: o.get("llm_score") or 0, reverse=True)
    liked.sort(key=lambda o: o.get("llm_score") or 0, reverse=True)
    applied.sort(key=lambda o: o.get("llm_score") or 0, reverse=True)

    return {
        "ranked": ranked,
        "liked": liked,
        "applied": applied,
        "unjudged": unjudged,
    }
