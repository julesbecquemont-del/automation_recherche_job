"""Jugement LLM (Gemini Flash) des offres non votées (étape 4e).

Le LLM est le juge classant : il attribue un `llm_score` (0-100), une `category`
et une `llm_note` à chaque offre. Le prompt inclut le profil candidat, les
préférences apprises (`learned_preferences`) et des few-shot examples.

Garde-fous (CLAUDE.md règle d'or #4) :
- Jamais sur une offre votée (like/dislike) ou candidatée (applied).
- Appels groupés par batch (≤ BATCH_SIZE offres / appel).
- Backoff exponentiel sur 429 / ResourceExhausted (free-tier Gemini).
- `judged_prefs_version` écrit à chaque mise à jour pour invalider le cache
  dès que `prefs_version` évolue.
"""
from __future__ import annotations

import json
import time
from typing import Callable

from ingestion import usage
from ingestion.config import PROJECT_ROOT, env, load_criteria
from ingestion.db import get_client
from ingestion.learning import get_few_shot_examples

DESCRIPTION_MAX = 600    # troncature de description envoyée au LLM (free-tier TPM)
BATCH_SIZE = 15          # offres par appel
INTER_CALL_DELAY = 1     # secondes entre deux appels (politesse free-tier)
MAX_RETRIES = 5
INITIAL_BACKOFF = 2      # secondes
MAX_BACKOFF = 60

SEED_PATH = PROJECT_ROOT / "config" / "seed_text.txt"


def _build_system_prompt(seed_text: str, learned_preferences: str | None,
                         few_shots: dict) -> str:
    pos = few_shots.get("positifs") or []
    neg = few_shots.get("negatifs") or []

    pos_block = "\n".join(
        f"  • « {e['title']} » @ {e['company']}"
        + (f" — {e['reason']}" if e.get("reason") else "")
        for e in pos
    ) or "  (aucun exemple disponible)"

    neg_block = "\n".join(
        f"  • « {e['title']} » @ {e['company']}"
        + (f" — {e['reason']}" if e.get("reason") else "")
        for e in neg
    ) or "  (aucun exemple disponible)"

    prefs_block = learned_preferences or "Aucune préférence synthétisée pour l'instant."

    return f"""\
Tu es un assistant qui aide un candidat à évaluer des offres d'alternance.

=== PROFIL CANDIDAT ===
{seed_text}

=== PRÉFÉRENCES APPRISES ===
{prefs_block}

=== EXEMPLES POSITIFS (offres appréciées) ===
{pos_block}

=== EXEMPLES NÉGATIFS (offres rejetées) ===
{neg_block}

=== INSTRUCTION ===
Pour chaque offre du message utilisateur, produis un JSON array avec, pour chaque élément :
- "idx" (int) : l'index fourni
- "relevance" (int 0-100) : pertinence pour ce candidat
  Barème indicatif :
    80-100 = fort match technique / politique publique / ingénierie EnR concrète
    50-79  = match partiel ou rôle généraliste dans une bonne organisation
    20-49  = peu aligné, mais pas hors-sujet
    0-19   = hors-sujet, commercial, comms, administratif ou greenwashing
  Sois sévère sur les postes purement commerciaux, communication, assistanat,
  reporting seul, greenwashing, et finance verte non-exigeante (fossile encore financé).
- "category" (string | null) : "public" | "conseil" | "ingenierie" | "climatetech" | "finance" | null
- "note" (string) : 1-2 phrases en français — pourquoi ça matche (ou pas) et le point de vigilance.

Réponds UNIQUEMENT avec le JSON array, sans markdown ni texte supplémentaire.\
"""


def _build_batch_payload(offers: list[dict], offset: int) -> str:
    """Sérialise un batch d'offres en JSON pour le LLM (idx = offset + position)."""
    items = []
    for i, o in enumerate(offers):
        desc = (o.get("description") or "")[:DESCRIPTION_MAX]
        items.append(
            {
                "idx": offset + i,
                "title": o.get("title"),
                "company": o.get("company"),
                "location": o.get("location"),
                "description": desc,
            }
        )
    return json.dumps(items, ensure_ascii=False)


def _call_with_backoff(generate_fn: Callable):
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


def _judge_offers(offers: list[dict], action: str, prefs_version: int) -> int:
    """Cœur du jugement : envoie les offres au LLM par batch et écrit les résultats.

    Retourne le nombre d'offres mises à jour avec succès.
    """
    if not offers:
        return 0

    cfg = load_criteria()
    model_name = cfg.get("llm_model", "gemini-flash-latest")
    seed_text = SEED_PATH.read_text(encoding="utf-8").strip()

    sb = get_client()

    prof = (
        sb.table("profile")
        .select("learned_preferences")
        .eq("id", 1)
        .single()
        .execute()
        .data
    )
    learned_preferences = (prof or {}).get("learned_preferences") or None

    few_shots = get_few_shot_examples()
    system_prompt = _build_system_prompt(seed_text, learned_preferences, few_shots)

    from google import genai
    from google.genai import types as gtypes

    genai_client = genai.Client(api_key=env("GEMINI_API_KEY"))

    def _generate(prompt: str):
        return genai_client.models.generate_content(
            model=model_name,
            contents=prompt,
            config=gtypes.GenerateContentConfig(
                system_instruction=system_prompt,
                response_mime_type="application/json",
            ),
        )

    id_by_offset = {i: o["id"] for i, o in enumerate(offers)}

    total = 0
    batches = [offers[i: i + BATCH_SIZE] for i in range(0, len(offers), BATCH_SIZE)]
    for batch_idx, batch in enumerate(batches):
        offset = batch_idx * BATCH_SIZE
        print(f"  📡 Batch {batch_idx + 1}/{len(batches)} ({len(batch)} offres)…")
        prompt = "Voici les offres à évaluer :\n" + _build_batch_payload(batch, offset)

        try:
            response = _call_with_backoff(lambda p=prompt: _generate(p))
        except Exception as exc:
            print(f"  ⚠️ Erreur batch {batch_idx + 1}, ignoré : {exc}")
            continue

        usage.log_usage(action, response)

        try:
            items = json.loads(response.text)
        except (json.JSONDecodeError, ValueError):
            print(f"  ⚠️ JSON illisible dans batch {batch_idx + 1}, ignoré.")
            continue

        for item in items:
            idx = item.get("idx")
            relevance = item.get("relevance")
            if idx is None or relevance is None:
                continue
            oid = id_by_offset.get(idx)
            if oid is None:
                continue
            try:
                relevance = int(relevance)
            except (TypeError, ValueError):
                continue

            category = (item.get("category") or "").strip() or None
            note = (item.get("note") or "").strip() or None

            update: dict = {
                "llm_score": relevance,
                "judged_prefs_version": prefs_version,
            }
            if category:
                update["category"] = category
            if note:
                update["llm_note"] = note

            sb.table("offers").update(update).eq("id", oid).execute()
            total += 1

        if batch_idx < len(batches) - 1:
            time.sleep(INTER_CALL_DELAY)

    return total


def _get_voted_ids() -> set[str]:
    """Retourne les offer_id qui ont au moins un feedback like/dislike/applied."""
    sb = get_client()
    rows = (
        sb.table("feedback")
        .select("offer_id")
        .in_("event", ["like", "dislike", "applied"])
        .execute()
        .data
    )
    return {r["offer_id"] for r in rows}


def _get_prefs_version() -> int:
    """Retourne le prefs_version courant du profil."""
    sb = get_client()
    prof = (
        sb.table("profile")
        .select("prefs_version")
        .eq("id", 1)
        .single()
        .execute()
        .data
    )
    return (prof or {}).get("prefs_version") or 0


def judge_new() -> int:
    """Juge toutes les offres actives non votées sans llm_score.

    Écrit llm_score, category, llm_note, judged_prefs_version.
    Action Gemini = "jugement_nouvelles".
    Retourne le nombre d'offres jugées.
    """
    prefs_version = _get_prefs_version()
    voted_ids = _get_voted_ids()

    sb = get_client()
    rows = (
        sb.table("offers")
        .select("id,title,company,location,description")
        .eq("status", "active")
        .is_("llm_score", "null")
        .execute()
        .data
    )
    offers = [o for o in rows if o["id"] not in voted_ids]

    print(f"  → judge_new : {len(offers)} offre(s) sans llm_score à juger.")
    return _judge_offers(offers, "jugement_nouvelles", prefs_version)


def rejudge_all() -> int:
    """Rejuge toutes les offres actives non votées dont les préférences ont évolué.

    Critère : judged_prefs_version IS NULL ou < prefs_version courant.
    Action Gemini = "rejugement_complet".
    Retourne le nombre d'offres rejugées.
    """
    prefs_version = _get_prefs_version()
    voted_ids = _get_voted_ids()

    sb = get_client()
    rows = (
        sb.table("offers")
        .select("id,title,company,location,description,judged_prefs_version")
        .eq("status", "active")
        .execute()
        .data
    )
    offers = [
        o for o in rows
        if o["id"] not in voted_ids
        and ((o.get("judged_prefs_version") is None)
             or (o["judged_prefs_version"] < prefs_version))
    ]

    print(f"  → rejudge_all : {len(offers)} offre(s) à rejuger (prefs_version={prefs_version}).")
    return _judge_offers(offers, "rejugement_complet", prefs_version)
