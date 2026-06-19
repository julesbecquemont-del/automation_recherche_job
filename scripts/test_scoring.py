"""Test moteur 4c : Rocchio + scoring cosinus + jugement LLM classant.

Séquence :
  1. Dédoublonnage incrémental (nouveaux uniquement).
  2. Vecteur-profil Rocchio (compute + persistance).
  3. Scoring cosinus de toutes les offres canoniques actives.
  4. Jugement LLM du pool cosinus → llm_score, category, note.
  5. Affichage top 15 par llm_score décroissant.

Usage : python scripts/test_scoring.py
"""
from __future__ import annotations

import sys
from pathlib import Path

# Sortie UTF-8 robuste (console Windows cp1252 sinon UnicodeEncodeError).
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

# Permet `python scripts/test_scoring.py` depuis la racine sans installer le package.
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from ingestion import dedup, llm_annotate, score  # noqa: E402
from ingestion.db import get_client  # noqa: E402

TOP_DISPLAY = 15


def main() -> None:
    print("=== Dédoublonnage (incrémental) ===")
    n_hash = dedup.backfill_dedup_hash(recompute=False)
    print(f"  {n_hash} dedup_hash calculé(s)")

    print("\n=== Vecteur-profil Rocchio ===")
    q = score.compute_profile_vector()
    row = (
        get_client().table("profile")
        .select("profile_vector,updated_at")
        .eq("id", 1)
        .single()
        .execute()
        .data
    )
    pv_ok = row.get("profile_vector") is not None
    print(f"  profile_vector renseigné : {pv_ok}  (dim : {len(q)})")
    print(f"  updated_at               : {row.get('updated_at')}")

    print("\n=== Scoring cosinus (toutes offres actives) ===")
    n_scored = score.score_offers(q)
    print(f"  {n_scored} offre(s) scorée(s)")

    print("\n=== Jugement LLM du pool cosinus ===")
    n_annot = llm_annotate.annotate_top_n()
    print(f"  {n_annot} offre(s) nouvellement jugée(s)")

    print(f"\n=== Classement top {TOP_DISPLAY} par llm_score ===")
    top = (
        get_client().table("offers")
        .select("title,company,source_name,score,llm_score,category,llm_note")
        .eq("status", "active")
        .not_.is_("llm_score", "null")
        .order("llm_score", desc=True)
        .limit(TOP_DISPLAY)
        .execute()
        .data
    )
    for i, o in enumerate(top, 1):
        title = (o.get("title") or "")[:55]
        company = o.get("company") or "?"
        cat = o.get("category") or "—"
        llm_s = o.get("llm_score")
        cos_s = o.get("score")
        score_str = f"llm={llm_s:3.0f}" if llm_s is not None else "llm=—"
        cos_str = f"cos={cos_s:+.3f}" if cos_s is not None else ""
        print(f"\n{i:2d}. [{score_str} | {cos_str}] « {title} » @ {company}")
        print(f"     source: {o.get('source_name')} | catégorie: {cat}")
        note = o.get("llm_note")
        if note:
            print(f"     Note: {note}")

    print("\nOK" if pv_ok and n_scored > 0 else "\n⚠️ Vérifier le pipeline")


if __name__ == "__main__":
    main()
