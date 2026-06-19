-- Migration 0003 : apprentissage continu, cache de jugement, journal de tokens.

-- Colonnes d'apprentissage sur le profil.
alter table profile
  add column if not exists learned_preferences text,
  add column if not exists prefs_version int not null default 0,
  add column if not exists last_synthesis_feedback_count int not null default 0;

-- Cache de jugement pour 4e : version de la synthèse au moment du dernier jugement.
-- Permet de détecter les offres non votées dont le jugement est devenu obsolète.
alter table offers
  add column if not exists judged_prefs_version int;

-- Journal de consommation de tokens (tous appels LLM).
create table if not exists usage_log (
  id uuid primary key default gen_random_uuid(),
  action text not null,
  prompt_tokens int,
  output_tokens int,
  total_tokens int,
  created_at timestamptz not null default now()
);
