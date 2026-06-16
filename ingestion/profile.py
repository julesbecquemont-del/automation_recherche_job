"""Amorçage du profil (cold-start).

Lit `config/seed_text.txt`, l'embedde en `query:`, et upsert dans la table
`profile` (singleton id=1) : `seed_text` + `seed_embedding`. `profile_vector`
(vecteur Rocchio) reste NULL — il sera calculé en partie 4b.
"""
from __future__ import annotations

from datetime import datetime, timezone

from ingestion.config import PROJECT_ROOT
from ingestion.db import get_client
from ingestion.embed import QUERY_PREFIX, embed_texts, to_pgvector

SEED_PATH = PROJECT_ROOT / "config" / "seed_text.txt"


def seed_profile() -> None:
    """Embedde le seed_text et l'upsert dans profile (id=1). profile_vector → NULL."""
    text = SEED_PATH.read_text(encoding="utf-8").strip()
    vector = embed_texts([text], QUERY_PREFIX)[0]

    get_client().table("profile").upsert(
        {
            "id": 1,
            "seed_text": text,
            "seed_embedding": to_pgvector(vector),
            "updated_at": datetime.now(timezone.utc).isoformat(),
        },
        on_conflict="id",
    ).execute()
