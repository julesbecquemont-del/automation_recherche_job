"""Connecteur La Bonne Alternance — API Apprentissage (nouvelle génération).

GET https://api.apprentissage.beta.gouv.fr/api/job/v1/search
Auth : header `Authorization: Bearer <LBA_TOKEN>`.
Params : romes (CSV), latitude, longitude, radius (10/30/60/100).
Réponse : { jobs: [JobOfferRead], recruiters: [...], warnings: [...] }.

La route de recherche renvoie déjà l'offre complète (description, etc.) :
pas besoin d'appel détail séparé. LBA = alternance par nature.
"""
from __future__ import annotations

import requests

from ingestion.config import env, load_criteria

SEARCH_URL = "https://api.apprentissage.beta.gouv.fr/api/job/v1/search"

_REMOTE_MAP = {"onsite": "none", "remote": "full", "hybrid": "hybrid"}


def _search(romes: str, lat: float, lon: float, radius: int, token: str) -> list[dict]:
    resp = requests.get(
        SEARCH_URL,
        params={"romes": romes, "latitude": lat, "longitude": lon, "radius": radius},
        headers={"Authorization": f"Bearer {token}", "Accept": "application/json"},
        timeout=30,
    )
    resp.raise_for_status()
    body = resp.json() or {}
    return body.get("jobs") or []


def _map_contract(contract: dict) -> str | None:
    types = [t.lower() for t in (contract.get("type") or [])]
    if any("apprentissage" in t for t in types):
        return "apprentissage"
    if any("profession" in t for t in types):
        return "professionnalisation"
    return "apprentissage"


def _normalize(job: dict) -> dict:
    identifier = job.get("identifier") or {}
    workplace = job.get("workplace") or {}
    location = workplace.get("location") or {}
    apply = job.get("apply") or {}
    contract = job.get("contract") or {}
    offer = job.get("offer") or {}
    publication = offer.get("publication") or {}
    romes = offer.get("rome_codes") or []

    return {
        "source_name": "lba",
        "external_id": str(identifier.get("id")),
        "url": apply.get("url"),
        "title": offer.get("title"),
        "company": workplace.get("name") or workplace.get("legal_name") or workplace.get("brand"),
        "description": offer.get("description"),
        "location": location.get("address"),
        "remote": _REMOTE_MAP.get(contract.get("remote"), "none"),
        "rome": romes[0] if romes else None,
        "contract_type": _map_contract(contract),
        "date_posted": publication.get("creation"),
        "raw": job,
    }


def fetch() -> list[dict]:
    """Retourne les offres LBA normalisées, dédupliquées par id intra-fetch."""
    criteria = load_criteria()
    romes = ",".join(criteria["rome_codes"])
    anchors = criteria["geo"]["anchors"]
    token = env("LBA_TOKEN")

    by_id: dict[str, dict] = {}
    for anchor in anchors:
        radius = int(anchor.get("radius_km", 30))
        jobs = _search(romes, anchor["lat"], anchor["lon"], radius, token)
        for job in jobs:
            norm = _normalize(job)
            if norm["external_id"]:
                by_id[norm["external_id"]] = norm
    return list(by_id.values())
