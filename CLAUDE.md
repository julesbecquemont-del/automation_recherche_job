# CLAUDE.md — automation_recherche_job

Outil **personnel, gratuit, légal et partageable** qui agrège des offres d'**alternance dans l'environnement**, les classe selon les préférences de l'utilisateur (moteur Rocchio + annotation LLM), et apprend de son retour (like / dislike / candidature). Front et orchestration dans une **app Streamlit locale**, mise à jour **à la demande**.

> **Source de vérité détaillée :** `cahier_des_charges_recherche_alternance_v2.md`. En cas de doute sur le *quoi*, s'y référer. Ce fichier-ci fixe le *comment* et les garde-fous.

---

## Règles d'or (non négociables)

1. **Jamais de scraping** des sites protégés (LinkedIn, Indeed, Welcome to the Jungle…). Acquisition **uniquement** par API officielles + alertes e-mail + ajout manuel.
2. **Tout doit tenir dans les free tiers.** Respecter les quotas (voir tableau plus bas) est une contrainte de conception, pas une option.
3. **Secrets dans `.env` local, jamais commités.** Maintenir un `.env.example` à jour, sans valeurs. `.env` figure dans `.gitignore`.
4. **LLM (Gemini Flash) avec parcimonie** : uniquement sur le **top-N** déjà pré-trié, en **batch**, avec **cache**, jamais sur le flux brut, jamais de réannotation. **Absent du chemin d'ajout manuel.**
5. **Mise à jour à la demande.** Rien ne tourne en continu, sauf un keep-alive Supabase hebdomadaire trivial. Le pipeline complet ne s'exécute qu'au clic « Mettre à jour ».
6. **Forkable.** Un tiers doit pouvoir cloner, remplir son `.env`, lancer `streamlit run`, éditer `config/criteria.yaml`, et l'avoir personnalisé sans toucher au code.

---

## Stack & conventions

- **Python 3.11+**, environnement virtuel + `requirements.txt`. `pip install` avec venv.
- **Streamlit** = front **et** orchestrateur (`app.py`).
- **Supabase** (Postgres) + extension **`pgvector`**. Migrations SQL dans `db/migrations/`.
- **Embeddings locaux** via `sentence-transformers`, modèle `intfloat/multilingual-e5-small` (**384 dim**). Préfixes `query:` / `passage:` requis. **La colonne `vector(384)` doit matcher le modèle** — si on change de modèle, on change la dimension.
- **Gemini Flash** pour l'annotation (batch + cache).
- **Extraction de page (ajout manuel)** : JSON-LD `JobPosting` (schema.org) si présent, sinon « readability », puis embedding du texte. **Aucun LLM.**
- **Code** : identifiants en anglais, **texte d'interface en français**, commentaires en français acceptés.
- **Config métier éditable** dans `config/criteria.yaml` (ROME, mots-clés, filtres géo/contrat, poids catégories, α/β/γ) — jamais en dur dans le code.

---

## Quotas (à respecter absolument)

| Service | Limite | Conséquence sur le code |
|---|---|---|
| France Travail | 10 req/s | Throttling client systématique |
| Jooble | **500 requêtes À VIE** | **Hors boucle MAJ.** Script séparé manuel + compteur persistant |
| Adzuna | Quota plan gratuit | 1 passe par MAJ maximum |
| Gemini | Free tier | Top-N seulement, batch + cache, pas de réannotation |
| Supabase | 500 Mo ; pause après 7 j d'inactivité | Keep-alive hebdo (GitHub Action triviale) |

---

## Règles métier

- **ROME (filet de précision)** : `A1303`, `H1206`, `A1204`.
- **Flux mots-clés (filet de rappel)** sur FT (`motsCles`) et Adzuna (`what`) : environnement, énergies renouvelables, biodiversité, RSE, développement durable, transition écologique. **Ne jamais élargir le ROME pour gagner du rappel — ajouter des mots-clés à la place.**
- **Filtres durs** : contrat = alternance ; géo = Île-de-France OU Rouen/Seine-Maritime OU 100 % télétravail ; statut actif.
- **Préférences douces (poids décroissant)** : public/policy > conseil > ingénierie technique > climate-tech.
- **Pétroliers** : malus de scoring sur l'entreprise, **partiellement compensé si l'offre est EnR** (elles restent visibles). Géré dans `score.py`, **pas dans l'embedding**.
- **Finance verte** : valorisée seulement si exigeante (pas de fossile, financement additionnel/impact) → jugement LLM, pas un code.
- **Dédoublonnage** : unique `(source_name, external_id)` (intra-source) + `dedup_hash = normalize(titre+entreprise+lieu)` (inter-sources), origines multiples conservées dans `seen_on`.

---

## Moteur de préférences (Rocchio)

`q = α·seed_embedding + β·moyenne_pondérée(likés) − γ·moyenne_pondérée(dislikés)`, normalisé.
- Poids par défaut dans `criteria.yaml` : `α=0.4, β=0.5, γ=0.3`.
- `applied` = positif fort. Pondération par `|rating|` (−2..+2).
- **Cold-start** : `q ≈ seed_embedding` (issu de `profile.seed_text`) tant qu'il y a peu de retours.
- Score = cosinus(offre, q), puis bonus de catégorie + malus pétrolier.

---

## À NE JAMAIS FAIRE

- Scraper un site protégé ou contourner un anti-bot.
- Committer `.env`, une clé, ou le mot de passe d'application Gmail.
- Appeler le LLM sur le flux brut, ou réannoter une offre déjà annotée.
- Mettre Jooble dans la boucle de MAJ.
- Élargir les codes ROME au lieu d'ajouter des mots-clés.
- Supprimer un e-mail d'alerte non encore parsé (on ne supprime que les e-mails « traités » de +7 j).
- Mettre des règles métier en dur dans le code (elles vont dans `criteria.yaml`).

---

## Ordre de construction

1. **Migrations** : tables `offers` / `feedback` / `profile`, `pgvector`, index (unique `(source_name, external_id)`, `dedup_hash`, index vectoriel).
2. **Sources API** : France Travail (ROME + mots-clés, OAuth2, throttling), La Bonne Alternance, Adzuna. *Donne des données réelles immédiatement pour tester la suite.*
3. **E-mail (IMAP)** + **ajout manuel** (JSON-LD/readability).
4. **Moteur** : `embed.py`, `dedup.py`, `score.py` (Rocchio), `llm_annotate.py`.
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

Le bouton **« Mettre à jour »** déclenche : refresh token FT → requêtes API (ROME + mots-clés) → lecture Gmail + marquage « traité » → normalisation + dédup → embeddings → recalcul de `q` + scoring → annotation LLM du top-N → nettoyage des mails traités de +7 j.
