"""Dédoublonnage des offres.

- Intra-source : déjà assuré par la clé unique `(source_name, external_id)` (db.py).
- Inter-sources : `dedup_hash = normalize(titre + entreprise + lieu)`. En cas de
  collision, on garde une offre canonique (priorité de source éditable dans
  criteria.yaml) et on liste les autres origines dans `seen_on`.
"""
from __future__ import annotations

import re
import unicodedata

from ingestion.config import load_criteria
from ingestion.db import get_client


def _normalize_city(location: str | None) -> str:
    """Nettoie la ville avant le hash : retire un préfixe département « 92 - ».

    Ex. « 92 - Nanterre » → « Nanterre », « 75 – Paris » → « Paris ».
    (Accents/ponctuation/casse sont gérés en aval par `compute_dedup_hash`.)
    Renforce le match inter-sources sans fuzzy : c'est toujours un match exact
    après normalisation.
    """
    if not location:
        return ""
    return re.sub(r"^\s*\d{2,3}\s*[-–—]\s*", "", location).strip()


def compute_dedup_hash(title: str | None, company: str | None, location: str | None) -> str:
    """Normalise titre+entreprise+lieu en une empreinte stable.

    Minuscules, accents supprimés (unicodedata NFKD), ponctuation retirée,
    espaces normalisés. La ville passe d'abord par `_normalize_city` (retrait
    d'un préfixe département). Champs manquants → chaîne vide.
    """
    raw = "|".join((title or "", company or "", _normalize_city(location)))
    decomposed = unicodedata.normalize("NFKD", raw)
    without_accents = "".join(c for c in decomposed if not unicodedata.combining(c))
    lowered = without_accents.lower()
    no_punct = re.sub(r"[^\w\s]", " ", lowered)
    return re.sub(r"\s+", " ", no_punct).strip()


def backfill_dedup_hash(recompute: bool = False) -> int:
    """Calcule `dedup_hash` pour les offres qui n'en ont pas. Retourne le nb traité.

    `recompute=True` : recharge **toutes** les offres et réécrit le hash (à lancer
    après un changement de normalisation, ex. ajout de `_normalize_city`).
    """
    client = get_client()
    query = client.table("offers").select("id,title,company,location")
    if not recompute:
        query = query.is_("dedup_hash", "null")
    rows = query.execute().data
    if not rows:
        return 0

    # UPDATE par ligne (un upsert partiel violerait NOT NULL sur source_type…).
    for r in rows:
        h = compute_dedup_hash(r.get("title"), r.get("company"), r.get("location"))
        client.table("offers").update({"dedup_hash": h}).eq("id", r["id"]).execute()
    return len(rows)


def _source_rank(offer: dict, priority: list[str]) -> int:
    """Rang de priorité d'une offre (plus petit = plus prioritaire).

    Cherche `source_name` dans la liste ; à défaut, si `source_type == 'email'`,
    utilise le rang de l'entrée 'email' ; sinon rang maximal (moins prioritaire).
    """
    source_name = offer.get("source_name") or ""
    if source_name in priority:
        return priority.index(source_name)
    if offer.get("source_type") == "email" and "email" in priority:
        return priority.index("email")
    return len(priority)


def get_canonical_offers(active_only: bool = True) -> list[dict]:
    """Retourne une offre canonique par `dedup_hash`, `seen_on` rempli.

    La canonique est choisie selon `source_priority` (criteria.yaml) puis, à égalité,
    la plus récemment ingérée. `seen_on` liste les autres origines du groupe.
    Les offres sans `dedup_hash` sont traitées chacune comme un groupe à part.
    Note : `seen_on` est rempli dans l'objet retourné, pas persisté en base (4a).
    """
    priority = load_criteria().get("source_priority", [])
    client = get_client()
    query = client.table("offers").select("*")
    if active_only:
        query = query.eq("status", "active")
    rows = query.execute().data

    groups: dict[str, list[dict]] = {}
    for r in rows:
        key = r.get("dedup_hash") or f"__nohash__{r['id']}"
        groups.setdefault(key, []).append(r)

    canonical: list[dict] = []
    for members in groups.values():
        members.sort(
            key=lambda o: (_source_rank(o, priority), -_ingested_ord(o)),
        )
        winner = members[0]
        winner["seen_on"] = [
            {
                "source_name": o.get("source_name"),
                "source_type": o.get("source_type"),
                "url": o.get("url"),
            }
            for o in members[1:]
        ]
        canonical.append(winner)

    return canonical


def _ingested_ord(offer: dict) -> float:
    """Clé de tri temporel : ISO `date_ingested` comparable (vide → 0)."""
    value = offer.get("date_ingested") or ""
    # Les timestamps ISO se comparent lexicographiquement ; on renvoie un proxy.
    return float(re.sub(r"\D", "", value)[:14] or 0)
