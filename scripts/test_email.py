"""Test de la source e-mail (Gmail IMAP).

Connecte, parse les alertes non traitées, upserte, marque « Traité », puis teste
le nettoyage en dry-run (liste ce qui serait supprimé sans rien supprimer).

Usage : python scripts/test_email.py
Note : 0 e-mail / 0 offre est normal si aucune alerte n'est encore configurée.
"""
from __future__ import annotations

import sys
from pathlib import Path

# Sortie UTF-8 robuste (console Windows cp1252 sinon UnicodeEncodeError).
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

# Permet `python scripts/test_email.py` depuis la racine sans installer le package.
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from ingestion.sources import email_alerts  # noqa: E402


def main() -> None:
    print("=== Ingestion e-mail (fetch_and_upsert) ===")
    try:
        result = email_alerts.fetch_and_upsert()
        print(f"  e-mails traités       : {result['emails_processed']}")
        print(f"  offres extraites      : {result['offers_extracted']}")
        print(f"  offres upsertées      : {result['offers_upserted']}")
        if result["emails_processed"] == 0:
            print("  (aucune alerte non traitée — normal si rien n'est configuré)")
    except Exception as e:  # noqa: BLE001
        print(f"  ERREUR : {type(e).__name__}: {e}")

    print("\n=== Nettoyage (cleanup_processed, dry-run) ===")
    try:
        to_delete = email_alerts.cleanup_processed(dry_run=True)
        print(f"  {len(to_delete)} e-mail(s) « Traité » de +{email_alerts.CLEANUP_DAYS}j "
              f"seraient supprimés (rien n'est supprimé en dry-run) :")
        for item in to_delete[:10]:
            print(f"    • [{item['date']}] {item['subject']}")
    except Exception as e:  # noqa: BLE001
        print(f"  ERREUR : {type(e).__name__}: {e}")


if __name__ == "__main__":
    main()
