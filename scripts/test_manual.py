"""Test de l'ajout manuel depuis une URL (sans LLM).

Usage : python scripts/test_manual.py <url>
Affiche les champs extraits (JSON-LD ou readability) ou le statut needs_manual.
"""
from __future__ import annotations

import sys
from pathlib import Path

# Sortie UTF-8 robuste (console Windows cp1252 sinon UnicodeEncodeError).
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

# Permet `python scripts/test_manual.py <url>` depuis la racine sans installer le package.
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from ingestion.sources import manual  # noqa: E402


def main() -> None:
    if len(sys.argv) < 2:
        print("Usage : python scripts/test_manual.py <url>")
        sys.exit(1)

    url = sys.argv[1]
    print(f"=== Ajout manuel : {url} ===")
    result = manual.add_from_url(url)
    print(f"  status : {result['status']}")

    if result["status"] != "ok":
        print(f"  raison : {result.get('reason')}")
        print("  → à compléter à la main (add_from_text)")
        return

    offer = result["offer"]
    print(f"  méthode        : {result['method']}")
    print(f"  title          : {offer.get('title')}")
    print(f"  company        : {offer.get('company')}")
    print(f"  location       : {offer.get('location')}")
    print(f"  contract_type  : {offer.get('contract_type')}")
    print(f"  date_posted    : {offer.get('date_posted')}")
    desc = offer.get("description") or ""
    print(f"  description    : {desc[:300]}{'…' if len(desc) > 300 else ''}")


if __name__ == "__main__":
    main()
