"""Point d'entrée de test des connecteurs API.

Lance chaque source, upserte dans Supabase, affiche le compte + des exemples.
Usage : python scripts/test_sources.py
"""
from __future__ import annotations

import sys
from pathlib import Path

# Permet `python scripts/test_sources.py` depuis la racine sans installer le package.
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from ingestion.db import upsert_offers  # noqa: E402
from ingestion.sources import adzuna, france_travail, lba  # noqa: E402

SOURCES = {
    "france_travail": france_travail.fetch,
    "lba": lba.fetch,
    "adzuna": adzuna.fetch,
}


def _preview(offer: dict) -> str:
    return (
        f"    • {offer.get('title') or '(sans titre)'}"
        f" — {offer.get('company') or '?'}"
        f" — {offer.get('location') or '?'}\n"
        f"      {offer.get('url') or ''}"
    )


def main() -> None:
    for name, fetch in SOURCES.items():
        print(f"\n=== {name} ===")
        try:
            offers = fetch()
        except Exception as e:  # noqa: BLE001 — on isole chaque source
            print(f"  ERREUR récupération : {type(e).__name__}: {e}")
            continue

        print(f"  {len(offers)} offres récupérées")
        try:
            sent = upsert_offers(offers)
            print(f"  {sent} offres upsertées (doublons intra-source ignorés)")
        except Exception as e:  # noqa: BLE001
            print(f"  ERREUR upsert : {type(e).__name__}: {e}")

        for offer in offers[:3]:
            print(_preview(offer))


if __name__ == "__main__":
    main()
