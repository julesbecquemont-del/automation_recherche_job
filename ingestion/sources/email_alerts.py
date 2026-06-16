"""Source e-mail (Gmail IMAP) — alertes des job boards.

Lit les e-mails d'alerte non encore traités, en extrait les offres par parsing
générique du HTML (liens + texte d'ancrage), puis marque chaque e-mail traité via
le label Gmail « Traité ». **On ne va jamais chercher la page liée** (souvent
protégée) : on n'embeddera que le texte présent dans l'e-mail.

Garde-fous (cahier des charges) :
- Un e-mail déjà étiqueté « Traité » n'est jamais relu (filtre `-label:Traité`).
- On ne supprime jamais un e-mail non traité : le nettoyage opère exclusivement
  dans le dossier « Traité ».

Notes Gmail/IMAP :
- « ajouter le label Traité » = copier le message dans le dossier `Traité`
  (le message reste en boîte de réception).
- « supprimer » = déplacer vers `[Gmail]/Trash`.
"""
from __future__ import annotations

import re
from datetime import datetime, timedelta, timezone

from bs4 import BeautifulSoup
from imap_tools import AND, MailBox
from imap_tools.imap_utf7 import utf7_encode

from ingestion.config import env
from ingestion.db import upsert_offers

IMAP_HOST = "imap.gmail.com"
PROCESSED_LABEL = "Traité"
TRASH_FOLDER = "[Gmail]/Trash"
CLEANUP_DAYS = 7

# Détection alternance dans le titre / teaser.
_ALT_RE = re.compile(
    r"alternance|apprentissage|alternant|professionnalisation", re.IGNORECASE
)

# Liens à ignorer : tracking, désinscription, réseaux sociaux, navigation.
_EXCLUDE_RE = re.compile(
    r"unsubscribe|désabonn|desabonn|désinscri|desinscri|preferences|privacy|"
    r"mentions-legales|facebook\.com|twitter\.com|x\.com|instagram\.com|"
    r"youtube\.com|linkedin\.com/company|/help|/aide|mailto:|/settings|/account",
    re.IGNORECASE,
)

# Mapping domaine expéditeur → source_name précis.
_DOMAIN_SOURCES = {
    "linkedin.com": "linkedin_alert",
    "welcometothejungle.com": "wttj_alert",
    "indeed.com": "indeed_alert",
    "apec.fr": "apec",
    "ademe.fr": "ademe",
    "place-emploi-public": "place_emploi_public",
    "choisirleservicepublic": "place_emploi_public",
    "makesense": "makesense_alert",
    "birdeo": "birdeo_alert",
}


def _source_name_from(from_addr: str | None) -> str:
    """Déduit source_name du domaine de l'expéditeur (défaut: email_alert)."""
    addr = (from_addr or "").lower()
    for fragment, name in _DOMAIN_SOURCES.items():
        if fragment in addr:
            return name
    return "email_alert"


def _detect_contract(text: str) -> str | None:
    """Renvoie 'professionnalisation' / 'apprentissage' si détecté, sinon None."""
    if not _ALT_RE.search(text):
        return None
    return "professionnalisation" if "professionnalisation" in text.lower() else "apprentissage"


def _clean_text(value: str | None) -> str:
    return re.sub(r"\s+", " ", value or "").strip()


def _extract_offers(msg, source_name: str) -> list[dict]:
    """Parse générique du HTML d'un e-mail d'alerte → liste d'offres.

    Heuristique : chaque `<a href>` http avec un texte d'ancrage substantiel et
    non exclu est considéré comme une annonce candidate. Le texte d'ancrage sert
    de titre ; le texte du conteneur parent (hors titre) sert de teaser/description.
    """
    html = msg.html or ""
    if not html and msg.text:
        # Pas de HTML : on n'a pas de structure de liens fiable, on s'abstient.
        return []

    soup = BeautifulSoup(html, "lxml")
    by_url: dict[str, dict] = {}

    for a in soup.find_all("a", href=True):
        url = a["href"].strip()
        if not url.lower().startswith("http"):
            continue
        if _EXCLUDE_RE.search(url):
            continue

        title = _clean_text(a.get_text())
        if len(title) < 8:  # ancres « cliquez ici », icônes, etc.
            continue
        if _EXCLUDE_RE.search(title):
            continue

        # Teaser : texte du parent proche, privé du titre.
        parent_text = _clean_text(a.parent.get_text()) if a.parent else ""
        teaser = _clean_text(parent_text.replace(title, "")) or None

        haystack = f"{title} {teaser or ''}"
        offer = {
            "source_type": "email",
            "source_name": source_name,
            "external_id": url,
            "url": url,
            "title": title,
            "company": None,
            "description": teaser or title,
            "location": None,
            "remote": "none",
            "rome": None,
            "contract_type": _detect_contract(haystack),
            "date_posted": msg.date.isoformat() if msg.date else None,
            "raw": {
                "subject": msg.subject,
                "from": msg.from_,
                "teaser": teaser,
            },
        }
        by_url[url] = offer  # dédup local par URL dans le mail

    return list(by_url.values())


def _ensure_label(mailbox: MailBox) -> None:
    """Crée le dossier/label « Traité » s'il n'existe pas déjà."""
    try:
        if not mailbox.folder.exists(PROCESSED_LABEL):
            mailbox.folder.create(PROCESSED_LABEL)
    except Exception:  # noqa: BLE001 — création best-effort, idempotente
        pass


def _split_processed(mailbox: MailBox) -> tuple[list[str], set[str]]:
    """Retourne (tous les UID INBOX, UID déjà étiquetés « Traité »).

    On lit le label Gmail (X-GM-LABELS) par message et on filtre en Python : c'est
    insensible à l'encodage modified-UTF-7 du label accentué, contrairement à une
    recherche IMAP `X-GM-RAW label:...` qui ne parse pas l'accent de façon fiable.
    """
    encoded = utf7_encode(PROCESSED_LABEL)  # ex. b'Trait&AOk-'
    typ, data = mailbox.client.uid("fetch", "1:*", "(X-GM-LABELS)")
    all_uids: list[str] = []
    processed: set[str] = set()
    for item in data:
        if not isinstance(item, (bytes, bytearray)):
            continue
        m = re.search(rb"UID (\d+)", item)
        if not m:
            continue
        uid = m.group(1).decode()
        all_uids.append(uid)
        if encoded in item:
            processed.add(uid)
    return all_uids, processed


def fetch_and_upsert() -> dict:
    """Lit les alertes non traitées, extrait + upserte les offres, marque traité.

    Retourne {emails_processed, offers_extracted, offers_upserted}.
    """
    user = env("GMAIL_ADDRESS")
    password = env("GMAIL_APP_PASSWORD")

    all_offers: list[dict] = []
    uids_to_mark: list[str] = []
    emails_processed = 0

    with MailBox(IMAP_HOST).login(user, password) as mailbox:
        _ensure_label(mailbox)

        # Non traités = INBOX privé des messages déjà étiquetés « Traité ».
        all_uids, processed = _split_processed(mailbox)
        todo = [u for u in all_uids if u not in processed]

        if todo:
            for msg in mailbox.fetch(
                f"UID {','.join(todo)}", mark_seen=False
            ):
                source_name = _source_name_from(msg.from_)
                offers = _extract_offers(msg, source_name)
                all_offers.extend(offers)
                uids_to_mark.append(msg.uid)
                emails_processed += 1

        offers_upserted = upsert_offers(all_offers) if all_offers else 0

        # Marquage « Traité » uniquement après parsing réussi de tous les mails.
        if uids_to_mark:
            mailbox.copy(uids_to_mark, PROCESSED_LABEL)

    return {
        "emails_processed": emails_processed,
        "offers_extracted": len(all_offers),
        "offers_upserted": offers_upserted,
    }


def cleanup_processed(days: int = CLEANUP_DAYS, dry_run: bool = False) -> list[dict]:
    """Supprime les e-mails « Traité » de plus de `days` jours.

    Opère exclusivement dans le dossier « Traité » → ne touche jamais un mail
    non traité. En dry_run : retourne ce qui *serait* supprimé sans rien supprimer.
    Retourne la liste [{uid, subject, date}] des messages concernés.
    """
    user = env("GMAIL_ADDRESS")
    password = env("GMAIL_APP_PASSWORD")
    cutoff = (datetime.now(timezone.utc) - timedelta(days=days)).date()

    concerned: list[dict] = []
    with MailBox(IMAP_HOST).login(user, password) as mailbox:
        if not mailbox.folder.exists(PROCESSED_LABEL):
            return []
        mailbox.folder.set(PROCESSED_LABEL)

        msgs = list(mailbox.fetch(AND(date_lt=cutoff), mark_seen=False))
        concerned = [
            {
                "uid": m.uid,
                "subject": m.subject,
                "date": m.date.isoformat() if m.date else None,
            }
            for m in msgs
        ]

        if not dry_run and msgs:
            mailbox.move([m.uid for m in msgs], TRASH_FOLDER)

    return concerned
