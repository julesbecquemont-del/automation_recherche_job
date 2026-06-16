"""Accès Supabase : client + upsert des offres (dédup intra-source)."""
from __future__ import annotations

from functools import lru_cache

from supabase import Client, create_client

from ingestion.config import env

# Colonnes de la table `offers` que les connecteurs ont le droit de renseigner.
# Les colonnes calculées plus tard (embedding/score/llm_note/dedup_hash/seen_on)
# sont laissées vides : on ne les envoie pas ici.
ALLOWED_COLUMNS = {
    "source_type",
    "source_name",
    "external_id",
    "url",
    "title",
    "company",
    "description",
    "location",
    "remote",
    "rome",
    "contract_type",
    "date_posted",
    "raw",
}

CHUNK_SIZE = 500


@lru_cache(maxsize=1)
def get_client() -> Client:
    """Client Supabase authentifié avec la clé service_role (bypass RLS)."""
    url = env("SUPABASE_URL")
    key = env("SUPABASE_SERVICE_KEY")
    return create_client(url, key)


def _clean(offer: dict) -> dict:
    """Ne garde que les colonnes autorisées ; source_type='api' par défaut.

    Les connecteurs API ne renseignent pas `source_type` → défaut 'api'.
    Les sources e-mail / manuel fournissent explicitement 'email' / 'manual',
    qui est alors préservé.
    """
    row = {k: v for k, v in offer.items() if k in ALLOWED_COLUMNS}
    row.setdefault("source_type", "api")
    return row


def upsert_offers(offers: list[dict]) -> int:
    """Upsert des offres avec `on conflict (source_name, external_id) do nothing`.

    Retourne le nombre de lignes envoyées (après nettoyage). Les doublons
    intra-source ne sont pas réinsérés grâce à ignore_duplicates=True.
    """
    rows = [_clean(o) for o in offers if o.get("external_id")]
    if not rows:
        return 0

    client = get_client()
    sent = 0
    for i in range(0, len(rows), CHUNK_SIZE):
        chunk = rows[i : i + CHUNK_SIZE]
        client.table("offers").upsert(
            chunk,
            on_conflict="source_name,external_id",
            ignore_duplicates=True,
        ).execute()
        sent += len(chunk)
    return sent
