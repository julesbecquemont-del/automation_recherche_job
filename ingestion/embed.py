"""Embeddings locaux via sentence-transformers (modèle e5 multilingue, 384 dim).

Le modèle `intfloat/multilingual-e5-small` impose des préfixes :
- `passage: …` pour les documents (offres),
- `query: …` pour les requêtes (profil / seed).
Les vecteurs sont normalisés (cosinus) et écrits en base au format texte pgvector
`"[v1,v2,...]"`.
"""
from __future__ import annotations

from functools import lru_cache

from ingestion.config import load_criteria
from ingestion.db import get_client

# Préfixes e5 (obligatoires).
PASSAGE_PREFIX = "passage: "
QUERY_PREFIX = "query: "


@lru_cache(maxsize=1)
def _get_model():
    """Charge le SentenceTransformer une seule fois (modèle depuis criteria.yaml)."""
    from sentence_transformers import SentenceTransformer

    model_name = load_criteria()["embedding_model"]
    return SentenceTransformer(model_name)


def embed_texts(texts: list[str], prefix: str, batch_size: int = 32) -> list[list[float]]:
    """Embedde une liste de textes avec le préfixe e5 donné. Vecteurs normalisés."""
    model = _get_model()
    prefixed = [f"{prefix}{t}" for t in texts]
    vectors = model.encode(
        prefixed,
        normalize_embeddings=True,
        batch_size=batch_size,
        show_progress_bar=False,
    )
    return [v.tolist() for v in vectors]


def to_pgvector(vec: list[float]) -> str:
    """Formate un vecteur en littéral texte pgvector : "[v1,v2,...]"."""
    return "[" + ",".join(repr(float(x)) for x in vec) + "]"


def embed_offers(batch_size: int = 64) -> int:
    """Embedde (titre + description) des offres sans embedding (incrémental).

    Écrit le vecteur en base par upsert chunké sur la PK `id`
    (ne touche que la colonne `embedding`). Retourne le nombre d'offres traitées.
    """
    client = get_client()
    rows = (
        client.table("offers")
        .select("id,title,description")
        .is_("embedding", "null")
        .execute()
        .data
    )
    if not rows:
        return 0

    texts = [f"{r.get('title') or ''}. {r.get('description') or ''}" for r in rows]

    count = 0
    for i in range(0, len(rows), batch_size):
        batch_rows = rows[i : i + batch_size]
        batch_texts = texts[i : i + batch_size]
        vectors = embed_texts(batch_texts, PASSAGE_PREFIX, batch_size=batch_size)
        # UPDATE par ligne : un upsert partiel violerait NOT NULL (source_type…)
        # car Postgres valide le tuple INSERT candidat avant de résoudre le conflit.
        for r, v in zip(batch_rows, vectors):
            client.table("offers").update(
                {"embedding": to_pgvector(v)}
            ).eq("id", r["id"]).execute()
            count += 1

    return count
