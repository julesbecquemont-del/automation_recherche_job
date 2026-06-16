"""Connecteur France Travail — API Offres d'emploi v2.

- OAuth2 client_credentials (token caché ~25 min).
- Recherche par codeROME et par motsCles, restreinte IDF + 76 et alternance (E2,FS).
- Passe nationale alternance + filtrage a posteriori 100 % télétravail.
- Throttle <= 10 req/s. Pagination via header Range (200/206).

Doc : https://francetravail.io / API Offres d'emploi v2.
"""
from __future__ import annotations

import re
import time

import requests

from ingestion.config import env, load_criteria

TOKEN_URL = "https://entreprise.francetravail.fr/connexion/oauth2/access_token"
SEARCH_URL = "https://api.francetravail.io/partenaire/offresdemploi/v2/offres/search"
SCOPE = "api_offresdemploiv2 o2dsoffre"

# natureContrat : E2 = professionnalisation, FS = apprentissage (alternance).
NATURE_ALTERNANCE = "E2,FS"

PAGE_SIZE = 150          # max autorisé par l'API
MAX_OFFERS_PER_QUERY = 600  # garde-fou (quota / volume)
MIN_INTERVAL_S = 0.12    # <= ~8 req/s, marge sous la limite 10 req/s
MAX_DEPARTMENTS = 5      # l'API refuse > 5 départements par requête

_REMOTE_RE = re.compile(
    r"t[ée]l[ée]travail\s*(total|complet|100|int[ée]gral)|100\s*%\s*t[ée]l[ée]travail|full\s*remote",
    re.IGNORECASE,
)

# Cache token en mémoire process.
_token: str | None = None
_token_expiry: float = 0.0
_last_request: float = 0.0


def _throttle() -> None:
    global _last_request
    delta = time.monotonic() - _last_request
    if delta < MIN_INTERVAL_S:
        time.sleep(MIN_INTERVAL_S - delta)
    _last_request = time.monotonic()


def _get_token() -> str:
    global _token, _token_expiry
    if _token and time.monotonic() < _token_expiry:
        return _token

    resp = requests.post(
        TOKEN_URL,
        params={"realm": "/partenaire"},
        data={
            "grant_type": "client_credentials",
            "client_id": env("FT_CLIENT_ID"),
            "client_secret": env("FT_CLIENT_SECRET"),
            "scope": SCOPE,
        },
        headers={"Content-Type": "application/x-www-form-urlencoded"},
        timeout=30,
    )
    resp.raise_for_status()
    payload = resp.json()
    _token = payload["access_token"]
    # marge de sécurité (token ~1500 s) -> on rafraîchit avant expiration
    _token_expiry = time.monotonic() + int(payload.get("expires_in", 1499)) - 60
    return _token


def _search(params: dict) -> list[dict]:
    """Pagine une requête /offres/search via le header Range, gère 200/206."""
    token = _get_token()
    headers = {"Authorization": f"Bearer {token}", "Accept": "application/json"}
    collected: list[dict] = []
    start = 0
    while start < MAX_OFFERS_PER_QUERY:
        end = start + PAGE_SIZE - 1
        page_headers = {**headers, "Range": f"offres {start}-{end}"}
        _throttle()
        resp = requests.get(SEARCH_URL, params=params, headers=page_headers, timeout=30)
        if resp.status_code == 204:  # aucun résultat
            break
        if resp.status_code not in (200, 206):
            resp.raise_for_status()
        body = resp.json() or {}
        batch = body.get("resultats") or []
        if not batch:
            break
        collected.extend(batch)
        if resp.status_code == 200 or len(batch) < PAGE_SIZE:
            break  # dernière page
        start += PAGE_SIZE
    return collected


def _map_remote(offre: dict) -> str:
    text = f"{offre.get('intitule', '')} {offre.get('description', '')}"
    if _REMOTE_RE.search(text):
        return "full"
    # certaines offres exposent un bloc dédié
    if str(offre.get("dureeTravailLibelleConverti", "")).lower().find("télétravail") >= 0:
        return "hybrid"
    return "none"


def _map_contract(offre: dict) -> str | None:
    nature = offre.get("natureContrat", "") or ""
    label = f"{nature} {offre.get('typeContratLibelle', '')}".lower()
    if "apprentissage" in label:
        return "apprentissage"
    if "profession" in label:
        return "professionnalisation"
    return "apprentissage"  # défaut : on n'interroge que l'alternance


def _normalize(offre: dict) -> dict:
    lieu = offre.get("lieuTravail") or {}
    origine = offre.get("origineOffre") or {}
    return {
        "source_name": "france_travail",
        "external_id": str(offre.get("id")),
        "url": origine.get("urlOrigine")
        or f"https://candidat.francetravail.fr/offres/recherche/detail/{offre.get('id')}",
        "title": offre.get("intitule"),
        "company": (offre.get("entreprise") or {}).get("nom"),
        "description": offre.get("description"),
        "location": lieu.get("libelle"),
        "remote": _map_remote(offre),
        "rome": offre.get("romeCode"),
        "contract_type": _map_contract(offre),
        "date_posted": offre.get("dateCreation"),
        "raw": offre,
    }


def fetch() -> list[dict]:
    """Retourne les offres FT normalisées (dédupliquées par id intra-fetch)."""
    criteria = load_criteria()
    rome_codes = criteria["rome_codes"]
    keywords = criteria["keywords"]
    all_departments = criteria["geo"]["departments"]
    allow_remote = criteria["geo"].get("allow_full_remote", True)

    # L'API limite à 5 départements par requête -> on découpe en tranches.
    dept_chunks = [
        ",".join(all_departments[i : i + MAX_DEPARTMENTS])
        for i in range(0, len(all_departments), MAX_DEPARTMENTS)
    ]

    by_id: dict[str, dict] = {}

    def collect(offres: list[dict], remote_only: bool = False) -> None:
        for o in offres:
            norm = _normalize(o)
            if remote_only and norm["remote"] != "full":
                continue
            if norm["external_id"]:
                by_id[norm["external_id"]] = norm

    base = {"natureContrat": NATURE_ALTERNANCE}

    # (a) par codeROME, restreint IDF + 76 (par tranches de <= 5 départements)
    for rome in rome_codes:
        for depts in dept_chunks:
            collect(_search({**base, "codeROME": rome, "departement": depts}))

    # (b) par motsCles, restreint IDF + 76 (par tranches de <= 5 départements)
    for kw in keywords:
        for depts in dept_chunks:
            collect(_search({**base, "motsCles": kw, "departement": depts}))

    # (c) passe nationale -> on ne garde que le 100 % télétravail
    if allow_remote:
        for rome in rome_codes:
            collect(_search({**base, "codeROME": rome}), remote_only=True)
        for kw in keywords:
            collect(_search({**base, "motsCles": kw}), remote_only=True)

    return list(by_id.values())
