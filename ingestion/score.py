"""Heuristiques de catégorie et détection pétrolier/EnR (étape 4d).

En 4d, `compute_profile_vector()` (Rocchio) et `score_offers()` (cosinus) ont été
retirés — le classement est désormais piloté par `llm_score` (LLM juge, 4c+).

Ce module conserve les heuristiques légères réutilisables par 4e dans le prompt de
jugement :
- `detect_category()` : libellé de catégorie par mots-clés (longue traîne, pas de LLM).
- `_is_oil()`, `_is_enr()` : détection pétrolier / EnR pour le malus de scoring.
- `_strip()` : normalisation texte robuste partagée.

Règles métier dans `config/criteria.yaml`, jamais en dur.
"""
from __future__ import annotations

import unicodedata

# Détection de catégorie : mots-clés (sans accents, minuscules) par catégorie.
# Ordre = préférence métier (public > conseil > ingénierie > climatetech > finance).
# Première catégorie qui matche un mot-clé dans (titre + entreprise + description).
CATEGORY_KEYWORDS: dict[str, list[str]] = {
    "public": ["ademe", "ministere", "region", "departement", "collectivite",
               "agence", "politique publique", "service public", "prefecture",
               "metropole", "etablissement public", "cerema", "ofb", "ineris"],
    "conseil": ["conseil", "cabinet", "carbone 4", "carbone4", "bilan carbone",
                "consulting", "consultant", "bureau d etudes carbone", "strategie"],
    "ingenierie": ["bureau d etudes", "eolien", "offshore", "photovoltaique",
                   "solaire", "ingenieur", "ingenierie", "developpeur enr",
                   "maitrise d oeuvre", "exploitation", "raccordement"],
    "climatetech": ["startup", "start-up", "plateforme", "saas", "logiciel",
                    "scale-up", "scaleup", "tech", "application", "produit"],
    "finance": ["fonds", "investissement", "investisseur", "financement",
                "private equity", "venture", "asset management", "impact investing"],
}


def _strip(text: str | None) -> str:
    """Minuscule, sans accents, espaces normalisés (pour matching robuste)."""
    decomposed = unicodedata.normalize("NFKD", text or "")
    without = "".join(c for c in decomposed if not unicodedata.combining(c))
    return " ".join(without.lower().split())


def detect_category(title: str | None, company: str | None, description: str | None) -> str | None:
    """Devine la catégorie d'une offre par mots-clés (heuristique documentée).

    Utilisée comme libellé de secours pour la longue traîne non jugée par le LLM.
    Retourne None si aucun mot-clé ne matche.
    """
    haystack = _strip(f"{title or ''} {company or ''} {description or ''}")
    for category, keywords in CATEGORY_KEYWORDS.items():
        if any(kw in haystack for kw in keywords):
            return category
    return None


def _is_oil(company: str | None, oil_companies: list[str]) -> bool:
    """L'entreprise figure-t-elle dans la liste pétrolière (casse/accents ignorés) ?"""
    name = _strip(company)
    if not name:
        return False
    return any(_strip(oil) in name for oil in oil_companies)


def _is_enr(title: str | None, description: str | None, enr_keywords: list[str]) -> bool:
    """L'offre mentionne-t-elle un mot-clé EnR (titre ou description) ?"""
    haystack = _strip(f"{title or ''} {description or ''}")
    return any(_strip(kw) in haystack for kw in enr_keywords)
