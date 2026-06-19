"""Apprentissage continu par synthèse des feedbacks utilisateur (étape 4d).

`update_learned_preferences()` produit une synthèse structurée (~10 lignes) à
partir des like/dislike/applied, et l'écrit dans `profile.learned_preferences`.
`get_few_shot_examples()` retourne les exemples positifs/négatifs pour le prompt
de jugement de 4e.

Règle d'or : un seul appel Gemini par synthèse, uniquement si ≥
`synthesis_min_new_feedback` nouveaux feedbacks depuis la dernière synthèse.
"""
from __future__ import annotations

import time
from datetime import datetime, timezone

from ingestion import usage
from ingestion.config import PROJECT_ROOT, env, load_criteria
from ingestion.db import get_client

SEED_PATH = PROJECT_ROOT / "config" / "seed_text.txt"

# Backoff exponentiel sur 429 (même paramètres que llm_annotate, pas de dépendance).
MAX_RETRIES = 5
INITIAL_BACKOFF = 2   # secondes
MAX_BACKOFF = 60      # plafond en secondes

_SYSTEM_INSTRUCTION = """\
Tu es un assistant qui aide un candidat à affiner ses préférences pour sa recherche
d'alternance en transition écologique. À partir de ses retours (like/dislike/applied),
tu produis une synthèse structurée de ses préférences, en 3 sections courtes :

**Préférences confirmées** — ce qui lui plaît et pourquoi.
**Rejets confirmés** — ce qu'il ne veut pas et pourquoi.
**Nuances et conditions** — préférences contextuelles, exceptions, gradations.

Sois factuel, concis (~10 lignes au total), et base-toi uniquement sur les signaux
fournis. Actualise la synthèse précédente si elle existe. Réponds en français.
"""


def _call_with_backoff_gen(generate_fn):
    """Appelle generate_fn() avec backoff exponentiel sur 429 et 503."""
    for attempt in range(MAX_RETRIES):
        try:
            return generate_fn()
        except Exception as exc:
            msg = str(exc)
            is_retryable = (
                "429" in msg
                or "503" in msg
                or "ResourceExhausted" in type(exc).__name__
                or "ServiceUnavailable" in type(exc).__name__
                or "UNAVAILABLE" in msg
            )
            if not is_retryable:
                raise
            if attempt == MAX_RETRIES - 1:
                raise
            wait = min(INITIAL_BACKOFF * (2 ** attempt), MAX_BACKOFF)
            code = "503" if "503" in msg or "UNAVAILABLE" in msg else "429"
            print(f"  ⏳ {code} reçu, attente {wait:.0f} s (tentative {attempt + 1}/{MAX_RETRIES})…")
            time.sleep(wait)
    raise RuntimeError("Backoff épuisé sans succès.")


def update_learned_preferences() -> str | None:
    """Synthétise les feedbacks en `profile.learned_preferences` (Gemini).

    Retourne le texte de la synthèse, ou None si le seuil de feedbacks n'est pas
    atteint.
    """
    cfg = load_criteria()
    min_new = cfg.get("synthesis_min_new_feedback", 3)
    applied_w = cfg.get("applied_strong_weight", 2)
    model_name = cfg.get("llm_model", "gemini-flash-latest")

    client = get_client()

    # Profil courant (prefs_version, last_synthesis_feedback_count, learned_preferences).
    prof = (
        client.table("profile")
        .select("prefs_version,last_synthesis_feedback_count,learned_preferences")
        .eq("id", 1)
        .single()
        .execute()
        .data
    )
    last_count = (prof or {}).get("last_synthesis_feedback_count", 0) or 0
    prefs_version = (prof or {}).get("prefs_version", 0) or 0
    existing_prefs = (prof or {}).get("learned_preferences") or None

    # Feedbacks + offres jointes.
    feedbacks = (
        client.table("feedback")
        .select("offer_id,event,rating")
        .execute()
        .data
    )
    n_total = len(feedbacks)

    if n_total - last_count < min_new:
        return None  # pas assez de nouveaux feedbacks pour déclencher une synthèse

    # Jointure manuelle : offres concernées par les feedbacks.
    offer_ids = list({f["offer_id"] for f in feedbacks})
    offers_map: dict[str, dict] = {}
    if offer_ids:
        rows = (
            client.table("offers")
            .select("id,title,company,llm_note")
            .in_("id", offer_ids)
            .execute()
            .data
        )
        offers_map = {r["id"]: r for r in rows}

    positifs, negatifs = [], []
    for f in feedbacks:
        offer = offers_map.get(f["offer_id"])
        if not offer:
            continue
        rating = f.get("rating") or 0
        event = f.get("event") or ""
        label = f"[CANDIDATURE] " if event == "applied" else ""
        reason = (offer.get("llm_note") or "")[:80]
        entry = f"- {label}« {offer.get('title')} » @ {offer.get('company')}"
        if reason:
            entry += f" — {reason}"
        if rating > 0:
            positifs.append(entry)
        elif rating < 0:
            negatifs.append(entry)

    # Construction du prompt.
    seed_text = SEED_PATH.read_text(encoding="utf-8").strip()
    parts = [f"Profil du candidat :\n{seed_text}\n"]
    if existing_prefs:
        parts.append(f"Synthèse existante à actualiser :\n{existing_prefs}\n")
    if positifs:
        parts.append("Offres aimées / candidature :\n" + "\n".join(positifs))
    if negatifs:
        parts.append("Offres rejetées :\n" + "\n".join(negatifs))
    prompt = "\n\n".join(parts)

    from google import genai as google_genai
    from google.genai import types as gtypes

    google_genai_client = google_genai.Client(api_key=env("GEMINI_API_KEY"))

    def _generate():
        return google_genai_client.models.generate_content(
            model=model_name,
            contents=prompt,
            config=gtypes.GenerateContentConfig(
                system_instruction=_SYSTEM_INSTRUCTION,
                response_mime_type="text/plain",
            ),
        )

    response = _call_with_backoff_gen(_generate)

    usage.log_usage("synthese", response)
    synthesis = (response.text or "").strip()

    client.table("profile").update(
        {
            "learned_preferences": synthesis,
            "prefs_version": prefs_version + 1,
            "last_synthesis_feedback_count": n_total,
            "updated_at": datetime.now(timezone.utc).isoformat(),
        }
    ).eq("id", 1).execute()

    return synthesis


def get_few_shot_examples() -> dict:
    """Retourne les few-shot examples positifs et négatifs pour le prompt de jugement.

    Structure : {"positifs": [{title, company, reason}, ...],
                 "negatifs": [{title, company, reason}, ...]}
    """
    cfg = load_criteria()
    k = cfg.get("few_shot_k", 3)

    client = get_client()
    feedbacks = (
        client.table("feedback")
        .select("offer_id,event,rating")
        .execute()
        .data
    )
    offer_ids = list({f["offer_id"] for f in feedbacks})
    offers_map: dict[str, dict] = {}
    if offer_ids:
        rows = (
            client.table("offers")
            .select("id,title,company,llm_note")
            .in_("id", offer_ids)
            .execute()
            .data
        )
        offers_map = {r["id"]: r for r in rows}

    positifs_raw = sorted(
        [f for f in feedbacks if (f.get("rating") or 0) > 0],
        key=lambda f: -(f.get("rating") or 0),
    )[:k]
    negatifs_raw = sorted(
        [f for f in feedbacks if (f.get("rating") or 0) < 0],
        key=lambda f: (f.get("rating") or 0),
    )[:k]

    def _fmt(fb_list: list[dict]) -> list[dict]:
        out = []
        for f in fb_list:
            offer = offers_map.get(f["offer_id"])
            if not offer:
                continue
            out.append(
                {
                    "title": offer.get("title"),
                    "company": offer.get("company"),
                    "reason": (offer.get("llm_note") or "")[:80],
                }
            )
        return out

    return {"positifs": _fmt(positifs_raw), "negatifs": _fmt(negatifs_raw)}
