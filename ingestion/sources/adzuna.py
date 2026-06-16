"""Connecteur Adzuna — agrégateur d'offres (France).

GET http://api.adzuna.com/v1/api/jobs/fr/search/{page}?app_id=&app_key=
Params : what (mots-clés), where (lieu), results_per_page, max_days_old.
Une seule passe par MAJ (quota plan gratuit). Adzuna n'a pas de filtre
contrat « alternance » natif → filtrage a posteriori sur titre + description.
"""
from __future__ import annotations

import re

import requests

from ingestion.config import env, load_criteria

BASE_URL = "http://api.adzuna.com/v1/api/jobs/fr/search"
RESULTS_PER_PAGE = 50
MAX_PAGES = 3            # garde-fou quota gratuit
MAX_DAYS_OLD = 60
WHERE_LOCATIONS = ["Paris", "Rouen"]

_ALT_RE = re.compile(r"alternance|apprentissage|professionnalisation|alternant", re.IGNORECASE)


def _is_alternance(result: dict) -> bool:
    text = f"{result.get('title', '')} {result.get('description', '')}"
    contract = str(result.get("contract_type", ""))
    return bool(_ALT_RE.search(text) or _ALT_RE.search(contract))


def _map_contract(result: dict) -> str:
    text = f"{result.get('title', '')} {result.get('description', '')}".lower()
    if "professionnalisation" in text:
        return "professionnalisation"
    return "apprentissage"


def _normalize(result: dict) -> dict:
    company = result.get("company") or {}
    location = result.get("location") or {}
    return {
        "source_name": "adzuna",
        "external_id": str(result.get("id")),
        "url": result.get("redirect_url"),
        "title": result.get("title"),
        "company": company.get("display_name"),
        "description": result.get("description"),
        "location": location.get("display_name"),
        "remote": "none",
        "rome": None,
        "contract_type": _map_contract(result),
        "date_posted": result.get("created"),
        "raw": result,
    }


def _search(what_or: str, where: str, page: int, app_id: str, app_key: str) -> list[dict]:
    resp = requests.get(
        f"{BASE_URL}/{page}",
        params={
            "app_id": app_id,
            "app_key": app_key,
            "what": "alternance",          # terme obligatoire (AND)
            "what_or": what_or,            # au moins un mot-clé environnement (OR)
            "where": where,
            "results_per_page": RESULTS_PER_PAGE,
            "max_days_old": MAX_DAYS_OLD,
            "content-type": "application/json",
        },
        timeout=30,
    )
    resp.raise_for_status()
    return (resp.json() or {}).get("results") or []


def fetch() -> list[dict]:
    """Retourne les offres Adzuna alternance normalisées, dédupliquées par id."""
    criteria = load_criteria()
    keywords = criteria["keywords"]
    app_id = env("ADZUNA_APP_ID")
    app_key = env("ADZUNA_APP_KEY")

    # what_or = au moins un de ces mots-clés (recall large, 1 requête par lieu/page).
    what_or = " ".join(keywords)

    by_id: dict[str, dict] = {}
    for where in WHERE_LOCATIONS:
        for page in range(1, MAX_PAGES + 1):
            results = _search(what_or, where, page, app_id, app_key)
            if not results:
                break
            for r in results:
                if not _is_alternance(r):
                    continue
                norm = _normalize(r)
                if norm["external_id"]:
                    by_id[norm["external_id"]] = norm
            if len(results) < RESULTS_PER_PAGE:
                break
    return list(by_id.values())
