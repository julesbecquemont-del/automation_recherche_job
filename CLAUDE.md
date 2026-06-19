# CLAUDE.md — automation_recherche_job

Outil **personnel, gratuit, légal et partageable** qui agrège des offres d'**alternance dans l'environnement**, les classe selon les préférences de l'utilisateur (LLM juge + apprentissage continu), et apprend de son retour (like / dislike / candidature). Front et orchestration dans une **app Streamlit locale**, mise à jour **à la demande**.

> **Source de vérité détaillée :** `cahier_des_charges_recherche_alternance_v2.md`. En cas de doute sur le *quoi*, s'y référer. Ce fichier-ci fixe le *comment* et les garde-fous.

---

## Règles d'or (non négociables)

1. **Jamais de scraping** des sites protégés (LinkedIn, Indeed, Welcome to the Jungle…). Acquisition **uniquement** par API officielles + alertes e-mail + ajout manuel.
2. **Tout doit tenir dans les free tiers.** Respecter les quotas (voir tableau plus bas) est une contrainte de conception, pas une option.
3. **Secrets dans `.env` local, jamais commités.** Maintenir un `.env.example` à jour, sans valeurs. `.env` figure dans `.gitignore`.
4. **LLM (Gemini Flash) avec parcimonie** : uniquement sur le **pool pré-filtré**, en **batch**, avec **cache**, jamais sur le flux brut. **Absent du chemin d'ajout manuel.** Jamais de rejugement automatique d'une offre **votée** (like/dislike/applied) — le vote utilisateur est une ancre définitive. Seules les offres non votées sont rejugées (nouvelles ou action explicite « Re-trier »).
5. **Mise à jour à la demande.** Rien ne tourne en continu, sauf un keep-alive Supabase hebdomadaire trivial. Le pipeline complet ne s'exécute qu'au clic « Mettre à jour ».
6. **Forkable.** Un tiers doit pouvoir cloner, remplir son `.env`, lancer `streamlit run`, éditer `config/criteria.yaml`, et l'avoir personnalisé sans toucher au code.

---

## Stack & conventions

- **Python 3.11+**, environnement virtuel + `requirements.txt`. `pip install` avec venv.
- **Streamlit** = front **et** orchestrateur (`app.py`).
- **Supabase** (Postgres) + extension **`pgvector`**. Migrations SQL dans `db/migrations/`. Les colonnes `offers.embedding` et `profile.profile_vector` existent en base mais sont dormantes (embeddings retirés du pipeline actif en 4d).
- **Gemini Flash** pour le jugement classant (`llm_score` 0-100), la synthèse des feedbacks (`learned_preferences`) et l'annotation (`llm_note`). Batch + cache. Journal de tokens dans `usage_log`.
- **`learning.py`** : synthèse LLM des feedbacks → `profile.learned_preferences` (texte structuré injecté dans le prompt de jugement). Déclenché si ≥ `synthesis_min_new_feedback` nouveaux feedbacks.
- **`usage.py`** : journalise chaque appel LLM dans `usage_log` (prompt/output/total tokens, action).
- **Extraction de page (ajout manuel)** : JSON-LD `JobPosting` (schema.org) si présent, sinon « readability ». **Aucun LLM.**
- **Code** : identifiants en anglais, **texte d'interface en français**, commentaires en français acceptés.
- **Config métier éditable** dans `config/criteria.yaml` (ROME, mots-clés, filtres géo/contrat, poids catégories, paramètres Gemini, seuils d'apprentissage) — jamais en dur dans le code.

---

## Quotas (à respecter absolument)

| Service | Limite | Conséquence sur le code |
|---|---|---|
| France Travail | 10 req/s | Throttling client systématique |
| Jooble | **500 requêtes À VIE** | **Hors boucle MAJ.** Script séparé manuel + compteur persistant |
| Adzuna | Quota plan gratuit | 1 passe par MAJ maximum |
| Gemini | Free tier | Pool pré-filtré seulement, batch + cache, backoff 429, journal `usage_log` |
| Supabase | 500 Mo ; pause après 7 j d'inactivité | Keep-alive hebdo (GitHub Action triviale) |

---

## Règles métier

- **ROME (filet de précision)** : `A1303`, `H1206`, `A1204`.
- **Flux mots-clés (filet de rappel)** sur FT (`motsCles`) et Adzuna (`what`) : environnement, énergies renouvelables, biodiversité, RSE, développement durable, transition écologique. **Ne jamais élargir le ROME pour gagner du rappel — ajouter des mots-clés à la place.**
- **Filtres durs** : contrat = alternance ; géo = Île-de-France OU Rouen/Seine-Maritime OU 100 % télétravail ; statut actif.
- **Préférences douces (poids décroissant)** : public/policy > conseil > ingénierie technique > climate-tech.
- **Pétroliers** : malus de scoring sur l'entreprise, **partiellement compensé si l'offre est EnR** (elles restent visibles). Communiqué au LLM dans le prompt système (`score.py` fournit `_is_oil` / `_is_enr`).
- **Finance verte** : valorisée seulement si exigeante (pas de fossile, financement additionnel/impact) → jugement LLM, pas un code.
- **Dédoublonnage** : unique `(source_name, external_id)` (intra-source) + `dedup_hash = normalize(titre+entreprise+lieu)` (inter-sources), origines multiples conservées dans `seen_on`.

---

## Moteur de préférences (LLM + apprentissage)

Classement final = `llm_score` (0-100, Gemini Flash). Le LLM reçoit pour chaque offre :
1. Le `seed_text` (profil candidat, `config/seed_text.txt`).
2. La `learned_preferences` synthétisée (préférences confirmées / rejets / nuances).
3. Les few-shot examples (`few_shot_k` offres liked + disliked).

`update_learned_preferences()` (module `learning.py`) se déclenche quand ≥
`synthesis_min_new_feedback` nouveaux feedbacks depuis la dernière synthèse.
`applied` compte comme positif fort (`applied_strong_weight`).

---

## À NE JAMAIS FAIRE

- Scraper un site protégé ou contourner un anti-bot.
- Committer `.env`, une clé, ou le mot de passe d'application Gmail.
- Appeler le LLM sur le flux brut.
- Rejuger automatiquement une offre votée (like/dislike/applied) — le vote est une ancre définitive.
- Mettre Jooble dans la boucle de MAJ.
- Élargir les codes ROME au lieu d'ajouter des mots-clés.
- Supprimer un e-mail d'alerte non encore parsé (on ne supprime que les e-mails « traités » de +7 j).
- Mettre des règles métier en dur dans le code (elles vont dans `criteria.yaml`).

---

## Ordre de construction

1. **Migrations** : tables `offers` / `feedback` / `profile` / `usage_log`, `pgvector`, index.
2. **Sources API** : France Travail (ROME + mots-clés, OAuth2, throttling), La Bonne Alternance, Adzuna. *Donne des données réelles immédiatement pour tester la suite.*
3. **E-mail (IMAP)** + **ajout manuel** (JSON-LD/readability).
4. **Moteur** : `dedup.py`, `llm_annotate.py` (jugement classant), `learning.py` (synthèse feedbacks), `usage.py` (journal tokens), `score.py` (heuristiques catégorie/pétrolier).
5. **App Streamlit** (`app.py`) : liste classée, total visible, 5 actions (ajout manuel, supprimer périmée/pourvue, like, dislike, j'ai candidaté), badges d'origine, liens directs, bouton « Mettre à jour ».
6. **Keep-alive** : `.github/workflows/keepalive.yml` (ping Supabase hebdomadaire).

---

## Lancer le projet

```bash
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env   # puis renseigner les secrets
streamlit run app.py
```

Le bouton **« Mettre à jour »** déclenche : refresh token FT → requêtes API (ROME + mots-clés) → lecture Gmail + marquage « traité » → normalisation + dédup → jugement LLM du pool (si nouvelles offres non jugées) → synthèse des feedbacks (si ≥ seuil) → nettoyage des mails traités de +7 j.
