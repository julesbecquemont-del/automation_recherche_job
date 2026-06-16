"""Ajout manuel d'une offre depuis une URL — sans LLM.

`add_from_url(url)` récupère la page (User-Agent navigateur normal) et extrait les
champs via le JSON-LD `JobPosting` (schema.org) si présent, sinon via un fallback
`<title>` + meta description + readability. Aucun appel à Gemini.

Si le fetch échoue (ex. 403 LinkedIn) ou ne donne rien d'exploitable, renvoie un
statut « needs_manual » ; l'utilisateur peut alors coller le contenu via
`add_from_text(url, title, company, description)` (l'UI viendra à l'étape 5).
"""
from __future__ import annotations

import json
import re

import requests
from bs4 import BeautifulSoup
from readability import Document

from ingestion.db import upsert_offers

USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/124.0 Safari/537.36"
)
TIMEOUT = 30

_ALT_RE = re.compile(
    r"alternance|apprentissage|alternant|professionnalisation", re.IGNORECASE
)


def _detect_contract(text: str) -> str | None:
    if not _ALT_RE.search(text or ""):
        return None
    return "professionnalisation" if "professionnalisation" in text.lower() else "apprentissage"


def _clean_text(value: str | None) -> str:
    return re.sub(r"\s+", " ", value or "").strip()


def _strip_html(value: str | None) -> str:
    if not value:
        return ""
    return _clean_text(BeautifulSoup(value, "lxml").get_text(" "))


def _find_job_posting(node) -> dict | None:
    """Cherche récursivement un objet @type=JobPosting (gère @graph et listes)."""
    if isinstance(node, list):
        for item in node:
            found = _find_job_posting(item)
            if found:
                return found
        return None
    if isinstance(node, dict):
        types = node.get("@type")
        types = types if isinstance(types, list) else [types]
        if "JobPosting" in types:
            return node
        if "@graph" in node:
            return _find_job_posting(node["@graph"])
    return None


def _format_location(job_location) -> str | None:
    """Concatène ville / région / CP depuis jobLocation (dict ou liste)."""
    if isinstance(job_location, list):
        job_location = job_location[0] if job_location else None
    if not isinstance(job_location, dict):
        return None
    address = job_location.get("address")
    if isinstance(address, str):
        return _clean_text(address) or None
    if not isinstance(address, dict):
        return None
    parts = [
        address.get("addressLocality"),
        address.get("addressRegion"),
        address.get("postalCode"),
        address.get("addressCountry") if isinstance(address.get("addressCountry"), str) else None,
    ]
    out = ", ".join(_clean_text(p) for p in parts if p)
    return out or None


def _from_jsonld(soup: BeautifulSoup) -> dict | None:
    """Extrait les champs d'un JobPosting JSON-LD, ou None si absent."""
    for tag in soup.find_all("script", type="application/ld+json"):
        raw = tag.string or tag.get_text()
        if not raw:
            continue
        try:
            data = json.loads(raw)
        except (json.JSONDecodeError, ValueError):
            continue
        job = _find_job_posting(data)
        if not job:
            continue

        org = job.get("hiringOrganization")
        company = org.get("name") if isinstance(org, dict) else (org if isinstance(org, str) else None)
        emp = job.get("employmentType")
        emp_text = " ".join(emp) if isinstance(emp, list) else (emp or "")
        title = _clean_text(job.get("title"))
        description = _strip_html(job.get("description"))

        return {
            "title": title or None,
            "company": _clean_text(company) or None,
            "location": _format_location(job.get("jobLocation")),
            "contract_type": _detect_contract(f"{emp_text} {title} {description}"),
            "date_posted": job.get("datePosted") or None,
            "description": description or None,
        }
    return None


def _from_readability(html: str, soup: BeautifulSoup) -> dict:
    """Fallback : <title> + meta description + texte principal (readability)."""
    title = _clean_text(soup.title.get_text()) if soup.title else None

    meta = soup.find("meta", attrs={"name": "description"}) or soup.find(
        "meta", attrs={"property": "og:description"}
    )
    meta_desc = _clean_text(meta.get("content")) if meta and meta.get("content") else ""

    try:
        main_text = _strip_html(Document(html).summary())
    except Exception:  # noqa: BLE001 — readability best-effort
        main_text = ""

    description = (meta_desc + "\n\n" + main_text).strip() or meta_desc or None
    body = f"{title or ''} {description or ''}"
    return {
        "title": title,
        "company": None,
        "location": None,
        "contract_type": _detect_contract(body),
        "date_posted": None,
        "description": description,
    }


def _build_offer(url: str, fields: dict, method: str, extra_raw: dict | None = None) -> dict:
    raw = {"method": method}
    if extra_raw:
        raw.update(extra_raw)
    return {
        "source_type": "manual",
        "source_name": "manual",
        "external_id": url,
        "url": url,
        "title": fields.get("title"),
        "company": fields.get("company"),
        "description": fields.get("description"),
        "location": fields.get("location"),
        "remote": "none",
        "rome": None,
        "contract_type": fields.get("contract_type"),
        "date_posted": fields.get("date_posted"),
        "raw": raw,
    }


def add_from_url(url: str) -> dict:
    """Récupère une page et upserte l'offre (JSON-LD → readability). Sans LLM.

    Retourne {status: 'ok', method, offer} si exploitable, sinon
    {status: 'needs_manual', url, reason} (sans upsert).
    """
    try:
        resp = requests.get(url, headers={"User-Agent": USER_AGENT}, timeout=TIMEOUT)
        resp.raise_for_status()
    except requests.RequestException as e:
        return {"status": "needs_manual", "url": url, "reason": f"fetch échoué : {e}"}

    html = resp.text
    soup = BeautifulSoup(html, "lxml")

    fields = _from_jsonld(soup)
    method = "jsonld"
    if not fields or not (fields.get("title") or fields.get("description")):
        fields = _from_readability(html, soup)
        method = "readability"

    if not (fields.get("title") or fields.get("description")):
        return {
            "status": "needs_manual",
            "url": url,
            "reason": "aucun champ exploitable (JSON-LD absent, page vide ou protégée)",
        }

    offer = _build_offer(url, fields, method, {"status_code": resp.status_code})
    upsert_offers([offer])
    return {"status": "ok", "method": method, "offer": offer}


def add_from_text(
    url: str,
    title: str,
    company: str | None = None,
    description: str | None = None,
) -> dict:
    """Crée une offre depuis un contenu collé à la main. Sans LLM.

    Retourne {status: 'ok', method: 'manual_text', offer}.
    """
    body = f"{title or ''} {description or ''}"
    fields = {
        "title": _clean_text(title) or None,
        "company": _clean_text(company) or None,
        "description": _clean_text(description) or None,
        "location": None,
        "contract_type": _detect_contract(body),
        "date_posted": None,
    }
    offer = _build_offer(url, fields, "manual_text")
    upsert_offers([offer])
    return {"status": "ok", "method": "manual_text", "offer": offer}
