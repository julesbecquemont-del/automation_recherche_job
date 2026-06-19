"""Test 4e : rejugement des offres non votées + classement.

Lance rejudge_all(), affiche le résumé de tokens et le top 15.

Vérifications attendues :
- Inddigo / AFD → dans la liste "liked" (épinglées)
- NaTran → absent du classement principal (disliked)
- CSTB → dans la liste "applied"
"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from ingestion import llm_annotate, ranking, usage


def main() -> None:
    print("=== Étape 4e — Rejugement + classement ===\n")

    # 1. Rejuger toutes les offres non votées dont prefs_version est dépassée.
    n = llm_annotate.rejudge_all()
    print(f"\n✅ Offres (re)jugées : {n}\n")

    # 2. Totaux de tokens.
    totals = usage.get_usage_totals()
    print(f"Tokens aujourd'hui  : {totals['today']:,}")
    print(f"Tokens 7 derniers j : {totals['last_7_days']:,}")
    print(f"Tokens cumulés      : {totals['cumul']:,}")
    if totals["by_action"]:
        print("Par action :")
        for action, toks in sorted(totals["by_action"].items()):
            print(f"  {action:<30} {toks:>8,}")
    print()

    # 3. Classement.
    result = ranking.get_ranked_offers()
    ranked = result["ranked"]
    liked = result["liked"]
    applied = result["applied"]
    unjudged = result["unjudged"]

    print(f"Offres dans le classement : {len(ranked)}")
    print(f"Offres likées (épinglées) : {len(liked)}")
    print(f"Offres candidatées        : {len(applied)}")
    print(f"Offres non encore jugées  : {unjudged}")
    print()

    print("── Top 15 (llm_score décroissant) ──")
    for i, o in enumerate(ranked[:15], 1):
        score = o.get("llm_score")
        score_str = f"{score:.0f}" if score is not None else "—"
        cat = o.get("category") or "?"
        print(f"  {i:2}. [{score_str:>3}] [{cat:<11}] {o.get('title', '?')[:55]} — {o.get('company', '?')}")

    if liked:
        print("\n── Offres likées (épinglées) ──")
        for o in liked:
            score = o.get("llm_score")
            score_str = f"{score:.0f}" if score is not None else "—"
            print(f"  ★ [{score_str:>3}] {o.get('title', '?')[:55]} — {o.get('company', '?')}")

    if applied:
        print("\n── Offres candidatées ──")
        for o in applied:
            score = o.get("llm_score")
            score_str = f"{score:.0f}" if score is not None else "—"
            print(f"  ✓ [{score_str:>3}] {o.get('title', '?')[:55]} — {o.get('company', '?')}")

    # Vérifications.
    print("\n── Vérifications ──")
    ranked_companies = {(o.get("company") or "").lower() for o in ranked}
    natran_in_ranked = any("natran" in c for c in ranked_companies)
    print(f"NaTran absent du classement : {'✅ OUI' if not natran_in_ranked else '❌ NON (problème !)'}")

    liked_companies = {(o.get("company") or "").lower() for o in liked}
    inddigo_liked = any("inddigo" in c for c in liked_companies)
    afd_liked = any("afd" in c or "agence française" in c for c in liked_companies)
    print(f"Inddigo dans likées         : {'✅ OUI' if inddigo_liked else '— non trouvé'}")
    print(f"AFD dans likées             : {'✅ OUI' if afd_liked else '— non trouvé'}")

    applied_companies = {(o.get("company") or "").lower() for o in applied}
    cstb_applied = any("cstb" in c for c in applied_companies)
    print(f"CSTB dans candidatées       : {'✅ OUI' if cstb_applied else '— non trouvé'}")


if __name__ == "__main__":
    main()
