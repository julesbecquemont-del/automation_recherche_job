"""Test moteur 4a : embeddings + dédoublonnage + amorçage du profil.

Embedde toutes les offres sans vecteur, backfille les dedup_hash, amorce le profil,
puis affiche les compteurs, des exemples de doublons inter-sources et l'état du
profil (id=1).

Usage : python scripts/test_engine_repr.py
"""
from __future__ import annotations

import sys
from pathlib import Path

# Sortie UTF-8 robuste (console Windows cp1252 sinon UnicodeEncodeError).
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

# Permet `python scripts/test_engine_repr.py` depuis la racine sans installer le package.
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from ingestion import dedup, embed, profile  # noqa: E402
from ingestion.db import get_client  # noqa: E402


def main() -> None:
    print("=== Embeddings ===")
    n_embedded = embed.embed_offers()
    print(f"  {n_embedded} offre(s) embeddée(s)")

    print("\n=== Dédoublonnage ===")
    n_hash = dedup.backfill_dedup_hash()
    print(f"  {n_hash} dedup_hash calculé(s)")

    total = len(get_client().table("offers").select("id").eq("status", "active").execute().data)
    canonical = dedup.get_canonical_offers(active_only=True)
    print(f"  {len(canonical)} offre(s) canonique(s) / {total} active(s) "
          f"({total - len(canonical)} doublon(s) éliminé(s))")

    # Exemples de doublons. On distingue inter-sources (>1 source_name distinct)
    # et intra-source, et on privilégie les inter-sources s'il y en a.
    dupes = [o for o in canonical if o.get("seen_on")]

    def sources_of(o: dict) -> list[str]:
        return [o["source_name"]] + [s["source_name"] for s in o["seen_on"]]

    cross = [o for o in dupes if len(set(sources_of(o))) > 1]
    intra = [o for o in dupes if len(set(sources_of(o))) == 1]
    print(f"\n=== Exemples de doublons ({len(dupes)} groupe(s) : "
          f"{len(cross)} inter-sources, {len(intra)} intra-source) ===")
    examples = (cross or intra)[:2]
    for o in examples:
        srcs = sources_of(o)
        kind = "inter-sources" if len(set(srcs)) > 1 else "intra-source"
        print(f"  • « {(o.get('title') or '')[:55]} » @ {o.get('company') or '?'}  [{kind}]")
        print(f"      canonique : {o['source_name']} | vues aussi : {srcs[1:]}")
        print(f"      dedup_hash: {o.get('dedup_hash')}")

    print("\n=== Amorçage du profil ===")
    profile.seed_profile()
    row = (
        get_client()
        .table("profile")
        .select("seed_text,seed_embedding,profile_vector")
        .eq("id", 1)
        .single()
        .execute()
        .data
    )
    seed_ok = bool(row.get("seed_text"))
    emb_ok = row.get("seed_embedding") is not None
    pv_null = row.get("profile_vector") is None
    print(f"  seed_text présent      : {seed_ok} ({len(row.get('seed_text') or '')} car.)")
    print(f"  seed_embedding présent : {emb_ok}")
    print(f"  profile_vector NULL    : {pv_null}  (attendu en 4a)")
    print("\nOK" if (seed_ok and emb_ok and pv_null) else "\n⚠️ Profil non conforme")


if __name__ == "__main__":
    main()
