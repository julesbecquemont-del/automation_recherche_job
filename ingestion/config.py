"""Chargement de la config métier (criteria.yaml) et des secrets (.env)."""
from __future__ import annotations

import os
from functools import lru_cache
from pathlib import Path

import yaml
from dotenv import load_dotenv

# Racine du projet = dossier parent de ingestion/
PROJECT_ROOT = Path(__file__).resolve().parent.parent
CRITERIA_PATH = PROJECT_ROOT / "config" / "criteria.yaml"

# Charge .env une seule fois à l'import du module.
load_dotenv(PROJECT_ROOT / ".env")


@lru_cache(maxsize=1)
def load_criteria() -> dict:
    """Retourne le contenu de config/criteria.yaml (mis en cache)."""
    with open(CRITERIA_PATH, "r", encoding="utf-8") as f:
        return yaml.safe_load(f)


def env(key: str, required: bool = True, default: str | None = None) -> str | None:
    """Lit une variable d'environnement depuis .env.

    Lève une erreur explicite si `required` et la valeur est absente/vide.
    """
    value = os.getenv(key, default)
    if required and not value:
        raise RuntimeError(
            f"Variable d'environnement manquante : {key}. "
            f"Renseigne-la dans {PROJECT_ROOT / '.env'} (voir .env.example)."
        )
    return value
