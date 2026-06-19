"""Annotation et jugement LLM (Gemini Flash) du pool de candidats (étape 4c).

Le LLM est désormais le **juge classant** : il attribue un `llm_score` (0-100)
mesurant la pertinence métier réelle de chaque offre pour le profil candidat,
ainsi qu'une `category` et une `note` courte.

Garde-fous (CLAUDE.md règle d'or #4) :
- Uniquement sur le pool pré-filtré par cosinus (`llm_candidate_pool` offres).
- En appels **groupés par batch** (≤ BATCH_SIZE offres / appel).
- **Cache strict** : on ne rejuge jamais une offre qui a déjà un `llm_score`.
- **Reset unique** : si des offres du pool ont un `llm_note` (hérité de 4b) mais
  pas encore de `llm_score` (nouveau champ 4c), on vide ces deux champs avant de
  les juger avec le nouveau format. Après le premier run 4c, cette condition n'est
  plus vérifiée.
- Backoff exponentiel sur 429 / ResourceExhausted (free-tier Gemini).
"""
from __future__ import annotations

import json
import time

from ingestion import usage
from ingestion.config import PROJECT_ROOT, env, load_criteria
from ingestion.db import get_client

DESCRIPTION_MAX = 800   # troncature de description envoyée au LLM
BATCH_SIZE = 13         # offres par appel (~3-4 appels pour 40)
INTER_CALL_DELAY = 1    # secondes entre deux appels (politesse free-tier)
MAX_RETRIES = 5         # tentatives max par batch en cas de 429
INITIAL_BACKOFF = 2     # secondes, délai initial avant le premier retry
MAX_BACKOFF = 60        # plafond en secondes

SEED_PATH = PROJECT_ROOT / "config" / "seed_text.txt"

# Prompt système : injecté avec le seed_text complet pour un jugement précis.
_SYSTEM_TEMPLATE = """\
Tu es un assistant qui aide un candidat à évaluer des offres d'alternance.

Voici le profil exact du candidat :
\"\"\"
{seed_text}
\"\"\"

Ta tâche : pour chaque offre fournie, retourner un objet JSON avec 3 champs :
- "relevance" (entier 0-100) : pertinence du **métier réel** de l'offre pour ce profil.
  Évalue le contenu des missions, pas l'habillage de l'entreprise.
  Barème indicatif :
    80-100 = fort match technique / politique publique / ingénierie EnR concrète
    50-79  = match partiel ou rôle généraliste dans une bonne organisation
    20-49  = peu aligné, mais pas hors-sujet
    0-19   = hors-sujet, commercial, comms, administratif ou greenwashing

  Sois sévère sur :
  • les postes purement commerciaux (chargé clientèle, vente, relation client)
  • les postes de communication / marketing / assistanat
  • les postes de conformité ou reporting seul (CSRD, extra-financier) sans dimension technique
  • le greenwashing : entreprise qui se revendique verte mais offre sans levier réel
  • la finance verte non-exigeante : fonds qui financent encore du fossile ou sans \
impact additionnel

- "category" : l'une de "public" | "conseil" | "ingenierie" | "climatetech" | "finance" | "autre"

- "note" : 1-2 phrases en français — pourquoi ça matche (ou pas) ET le point de vigilance principal.
  Sois direct et factuel, pas de langue de bois.

Réponds UNIQUEMENT par un tableau JSON (sans texte autour) :
[{{"id": "...", "relevance": 42, "category": "conseil", "note": "..."}}]
"""


def _build_payload(offers: list[dict]) -> str:
    """Sérialise un batch d'offres en JSON pour le LLM."""
    items = []
    for o in offers:
        desc = (o.get("description") or "")[:DESCRIPTION_MAX]
        items.append(
            {
                "id": o["id"],
                "titre": o.get("title"),
                "entreprise": o.get("company"),
                "lieu": o.get("location"),
                "description": desc,
            }
        )
    return json.dumps(items, ensure_ascii=False)


def _call_with_backoff(model, prompt: str):
    """Appelle model.generate_content avec backoff exponentiel sur 429.

    Retourne l'objet réponse complet (pas juste .text) pour que l'appelant
    puisse loguer l'usage. Lève l'exception pour tout autre type d'erreur.
    """
    import google.api_core.exceptions as gexc

    for attempt in range(MAX_RETRIES):
        try:
            return model.generate_content(
                prompt,
                generation_config={"response_mime_type": "application/json"},
            )
        except gexc.ResourceExhausted:
            if attempt == MAX_RETRIES - 1:
                raise
            wait = min(INITIAL_BACKOFF * (2 ** attempt), MAX_BACKOFF)
            print(f"  ⏳ 429 reçu, attente {wait:.0f} s (tentative {attempt + 1}/{MAX_RETRIES})…")
            time.sleep(wait)
    raise RuntimeError("Backoff épuisé sans succès.")  # jamais atteint


def annotate_top_n() -> int:
    """Juge le pool cosinus et écrit `llm_score`, `category`, `llm_note`.

    Retourne le nombre d'offres nouvellement annotées.
    """
    cfg = load_criteria()
    pool_size = cfg.get("llm_candidate_pool", 40)
    model_name = cfg.get("llm_model", "gemini-flash-latest")
    seed_text = SEED_PATH.read_text(encoding="utf-8").strip()

    client = get_client()

    # Pool : top `pool_size` offres actives triées par score (cosinus) décroissant.
    pool = (
        client.table("offers")
        .select("id,title,company,location,description,llm_note,llm_score")
        .eq("status", "active")
        .not_.is_("score", "null")
        .order("score", desc=True)
        .limit(pool_size)
        .execute()
        .data
    )

    # Reset unique (4b → 4c) : offres avec llm_note hérité mais sans llm_score.
    to_reset = [
        o for o in pool
        if o.get("llm_note") and o.get("llm_score") is None
    ]
    if to_reset:
        reset_ids = [o["id"] for o in to_reset]
        print(f"  🔄 Reset unique 4b→4c : {len(reset_ids)} offre(s) vidée(s) avant re-jugement.")
        for oid in reset_ids:
            client.table("offers").update(
                {"llm_note": None, "llm_score": None}
            ).eq("id", oid).execute()
        # Mettre à jour les objets locaux pour la suite.
        for o in to_reset:
            o["llm_note"] = None
            o["llm_score"] = None

    # Cache : on ne rejuge pas les offres ayant déjà un llm_score.
    to_judge = [o for o in pool if o.get("llm_score") is None]
    if not to_judge:
        return 0

    import google.generativeai as genai

    genai.configure(api_key=env("GEMINI_API_KEY"))
    system_instruction = _SYSTEM_TEMPLATE.format(seed_text=seed_text)
    model = genai.GenerativeModel(model_name, system_instruction=system_instruction)

    total = 0
    batches = [to_judge[i: i + BATCH_SIZE] for i in range(0, len(to_judge), BATCH_SIZE)]
    for batch_idx, batch in enumerate(batches):
        print(f"  📡 Batch {batch_idx + 1}/{len(batches)} ({len(batch)} offres)…")
        prompt = "Voici les offres à évaluer :\n" + _build_payload(batch)
        try:
            response = _call_with_backoff(model, prompt)
        except Exception as exc:
            print(f"  ⚠️ Erreur batch {batch_idx + 1}, ignoré : {exc}")
            continue

        usage.log_usage("jugement", response)

        try:
            items = json.loads(response.text)
        except (json.JSONDecodeError, ValueError):
            print(f"  ⚠️ JSON illisible dans batch {batch_idx + 1}, ignoré.")
            continue

        valid_ids = {o["id"] for o in batch}
        for item in items:
            oid = item.get("id")
            relevance = item.get("relevance")
            category = (item.get("category") or "").strip() or None
            note = (item.get("note") or "").strip() or None
            if oid not in valid_ids or relevance is None:
                continue
            try:
                relevance = int(relevance)
            except (TypeError, ValueError):
                continue
            update: dict = {"llm_score": relevance}
            if category:
                update["category"] = category
            if note:
                update["llm_note"] = note
            client.table("offers").update(update).eq("id", oid).execute()
            total += 1

        if batch_idx < len(batches) - 1:
            time.sleep(INTER_CALL_DELAY)

    return total
