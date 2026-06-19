"""Journal de consommation de tokens Gemini (étape 4d).

Chaque appel LLM doit logguer son coût via `log_usage(action, response)`.
`get_usage_totals()` renvoie les totaux pour le suivi du free tier.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

from ingestion.db import get_client


def log_usage(action: str, response) -> None:
    """Insère une ligne dans `usage_log` avec les tokens de la réponse Gemini.

    Extrait `usage_metadata` de la réponse ; si absent (réponse inattendue),
    log quand même avec tokens = 0 plutôt que de planter.
    """
    prompt_tokens = output_tokens = total_tokens = 0
    try:
        meta = getattr(response, "usage_metadata", None)
        if meta is not None:
            prompt_tokens = getattr(meta, "prompt_token_count", 0) or 0
            output_tokens = getattr(meta, "candidates_token_count", 0) or 0
            total_tokens = getattr(meta, "total_token_count", 0) or 0
    except Exception:
        pass  # ne jamais planter sur le logging

    get_client().table("usage_log").insert(
        {
            "action": action,
            "prompt_tokens": prompt_tokens,
            "output_tokens": output_tokens,
            "total_tokens": total_tokens,
        }
    ).execute()


def get_usage_totals() -> dict:
    """Retourne les totaux de tokens par fenêtre temporelle et par action.

    Structure retournée :
    {
        "today": int,        # tokens depuis minuit UTC
        "last_7_days": int,  # tokens sur les 7 derniers jours
        "cumul": int,        # tous tokens confondus
        "by_action": {action: total_tokens, ...}
    }
    """
    rows = get_client().table("usage_log").select("action,total_tokens,created_at").execute().data

    now = datetime.now(timezone.utc)
    start_today = now.replace(hour=0, minute=0, second=0, microsecond=0)
    start_7d = now - timedelta(days=7)

    today = last_7d = cumul = 0
    by_action: dict[str, int] = {}

    for r in rows:
        tokens = r.get("total_tokens") or 0
        ts_raw = r.get("created_at") or ""
        # Parse ISO timestamp (Supabase retourne "2026-06-19T12:34:56+00:00" ou similaire).
        try:
            ts = datetime.fromisoformat(ts_raw.replace("Z", "+00:00"))
        except (ValueError, AttributeError):
            ts = None

        cumul += tokens
        if ts and ts >= start_7d:
            last_7d += tokens
        if ts and ts >= start_today:
            today += tokens

        action = r.get("action") or "?"
        by_action[action] = by_action.get(action, 0) + tokens

    return {
        "today": today,
        "last_7_days": last_7d,
        "cumul": cumul,
        "by_action": by_action,
    }
