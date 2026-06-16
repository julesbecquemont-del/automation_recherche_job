create extension if not exists vector;

create table if not exists offers (
  id uuid primary key default gen_random_uuid(),
  source_type text not null,            -- api | email | manual
  source_name text not null,            -- france_travail, lba, adzuna, jooble, wttj_alert, ademe, manual...
  external_id text,
  url text,
  title text,
  company text,
  description text,
  location text,
  remote text,                          -- none | hybrid | full
  rome text,
  contract_type text,                   -- apprentissage | professionnalisation
  category text,                        -- public | conseil | ingenierie | climatetech | finance
  date_posted timestamptz,
  date_ingested timestamptz not null default now(),
  status text not null default 'active',-- active | expired | filled | applied
  embedding vector(384),
  score double precision,
  llm_note text,
  dedup_hash text,
  seen_on jsonb not null default '[]'::jsonb,
  raw jsonb
);

create unique index if not exists offers_source_extid_uidx on offers (source_name, external_id);
create index if not exists offers_dedup_hash_idx on offers (dedup_hash);
create index if not exists offers_status_idx on offers (status);
create index if not exists offers_embedding_idx on offers using hnsw (embedding vector_cosine_ops);

create table if not exists feedback (
  id uuid primary key default gen_random_uuid(),
  offer_id uuid not null references offers(id) on delete cascade,
  event text not null,                  -- like | dislike | applied
  rating int not null,                  -- -2..+2
  created_at timestamptz not null default now()
);
create index if not exists feedback_offer_idx on feedback (offer_id);

create table if not exists profile (
  id int primary key,
  seed_text text,
  seed_embedding vector(384),
  profile_vector vector(384),
  weights jsonb not null default '{"alpha":0.4,"beta":0.5,"gamma":0.3}'::jsonb,
  updated_at timestamptz not null default now()
);

insert into profile (id, seed_text) values (1, null)
on conflict (id) do nothing;
