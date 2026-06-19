-- Migration 0004 : suppression des colonnes vectorielles dormantes.
--
-- Les colonnes embedding / score / seed_embedding / profile_vector / weights
-- ne sont plus alimentées depuis la suppression de sentence-transformers (étape 4d).
-- L'index HNSW est supprimé en premier pour éviter une erreur de dépendance.

DROP INDEX IF EXISTS offers_embedding_idx;

ALTER TABLE offers DROP COLUMN IF EXISTS embedding;
ALTER TABLE offers DROP COLUMN IF EXISTS score;

ALTER TABLE profile DROP COLUMN IF EXISTS seed_embedding;
ALTER TABLE profile DROP COLUMN IF EXISTS profile_vector;
ALTER TABLE profile DROP COLUMN IF EXISTS weights;
