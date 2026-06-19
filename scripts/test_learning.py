"""Test moteur 4d : apprentissage continu + journal de tokens.

Insère des feedbacks d'exemple, déclenche la synthèse des préférences, affiche
la synthèse produite, prefs_version, les few-shot examples et les totaux de tokens.

Usage : python scripts/test_learning.py
"""
from __future__ import annotations

import sys
from pathlib import Path

# Sortie UTF-8 robuste (console Windows cp1252 sinon UnicodeEncodeError).
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from ingestion import learning, usage  # noqa: E402
from ingestion.db import get_client  # noqa: E402

# Feedbacks d'exemple à insérer.
# Format : (entreprise_substr, titre_substr, event, rating)
EXAMPLE_FEEDBACKS = [
    ("Inddigo",           "Technicien efficacit",   "like",    1),
    ("Agence Française",  "programme de recherche",  "like",    1),
    ("NaTran",            "Exploitation Réseau",     "dislike", -1),
    ("NaTran",            "exploitation réseau",     "dislike", -1),
    ("Caisse d'Epargne",  "Chargé de Clientèle",    "dislike", -1),
    ("CSTB",              "QUALITE",                 "applied", 2),
]


def _find_offer(client, company_substr: str, title_substr: str) -> str | None:
    """Cherche une offre active par sous-chaîne insensible à la casse."""
    rows = (
        client.table("offers")
        .select("id,title,company")
        .eq("status", "active")
        .ilike("company", f"%{company_substr}%")
        .execute()
        .data
    )
    title_low = title_substr.lower()
    for r in rows:
        if title_low in (r.get("title") or "").lower():
            return r["id"]
    return None


def _insert_feedbacks(client) -> int:
    """Insère les feedbacks d'exemple (idempotent par offer_id)."""
    existing = {
        r["offer_id"]
        for r in client.table("feedback").select("offer_id").execute().data
    }
    inserted = 0
    for company_sub, title_sub, event, rating in EXAMPLE_FEEDBACKS:
        oid = _find_offer(client, company_sub, title_sub)
        if oid is None:
            print(f"  ⚠️ Offre non trouvée : {company_sub!r} / {title_sub!r}")
            continue
        if oid in existing:
            print(f"  ✓ Feedback déjà présent : {company_sub!r} / {title_sub!r}")
            continue
        client.table("feedback").insert(
            {"offer_id": oid, "event": event, "rating": rating}
        ).execute()
        existing.add(oid)
        print(f"  + Feedback inséré ({event:7s} {rating:+d}) : {company_sub!r}")
        inserted += 1
    return inserted


def main() -> None:
    client = get_client()

    print("=== Feedbacks d'exemple ===")
    n = _insert_feedbacks(client)
    print(f"  {n} feedback(s) nouvellement inséré(s)")

    print("\n=== Synthèse des préférences (update_learned_preferences) ===")
    synthesis = learning.update_learned_preferences()
    if synthesis is None:
        print("  (seuil non atteint ou déjà à jour)")
    else:
        print(synthesis)

    print("\n=== Profil (prefs_version) ===")
    prof = (
        client.table("profile")
        .select("prefs_version,last_synthesis_feedback_count")
        .eq("id", 1)
        .single()
        .execute()
        .data
    )
    print(f"  prefs_version                   : {prof.get('prefs_version')}")
    print(f"  last_synthesis_feedback_count   : {prof.get('last_synthesis_feedback_count')}")

    print("\n=== Few-shot examples ===")
    examples = learning.get_few_shot_examples()
    for label, items in [("Positifs", examples["positifs"]), ("Négatifs", examples["negatifs"])]:
        print(f"  {label} :")
        if not items:
            print("    (aucun)")
        for ex in items:
            reason = f" — {ex['reason']}" if ex.get("reason") else ""
            print(f"    • « {ex.get('title', '')[:50]} » @ {ex.get('company', '?')}{reason}")

    print("\n=== Totaux de tokens (usage_log) ===")
    totals = usage.get_usage_totals()
    print(f"  Aujourd'hui     : {totals['today']:,} tokens")
    print(f"  7 derniers jours: {totals['last_7_days']:,} tokens")
    print(f"  Cumul           : {totals['cumul']:,} tokens")
    print("  Par action :")
    for action, tok in sorted(totals["by_action"].items()):
        print(f"    {action:15s}: {tok:,} tokens")

    print("\nOK")


if __name__ == "__main__":
    main()
