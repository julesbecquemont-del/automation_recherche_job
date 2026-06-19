-- Migration 0002 : ajout du verdict de pertinence LLM (0-100) sur les offres.
-- NULL = offre non encore jugée par le LLM.
alter table offers
  add column if not exists llm_score double precision;
