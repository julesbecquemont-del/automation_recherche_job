"""Utilitaires de format vectoriel pgvector (étape 4d : sentence-transformers retiré).

Les fonctions d'embedding (embed_texts, embed_offers, _get_model) et la dépendance
`sentence-transformers` ont été supprimées en 4d — le cosinus n'est plus dans le
pipeline actif. Les colonnes `offers.embedding` et `profile.profile_vector` restent
dormantes en base (pas de migration destructrice).

Ce module conserve uniquement `to_pgvector` / `from_pgvector` comme utilitaires
bas-niveau potentiellement réutilisables.
"""
from __future__ import annotations


def to_pgvector(vec: list[float]) -> str:
    """Formate un vecteur en littéral texte pgvector : "[v1,v2,...]"."""
    return "[" + ",".join(repr(float(x)) for x in vec) + "]"


def from_pgvector(value: str | list[float] | None) -> list[float] | None:
    """Parse un vecteur relu depuis Supabase (texte pgvector "[...]" ou liste).

    Retourne None si la valeur est absente. Symétrique de `to_pgvector`.
    """
    if value is None:
        return None
    if isinstance(value, list):
        return [float(x) for x in value]
    return [float(x) for x in value.strip().lstrip("[").rstrip("]").split(",") if x.strip()]
