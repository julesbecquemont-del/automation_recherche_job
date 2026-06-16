# Cahier des charges V2 — Automatisation de recherche d'alternance (environnement)

> Document de spécification destiné à être suivi par **Claude Code**.
> Il décrit *quoi* construire et *sous quelles contraintes*, pas le code lui-même.
> Le `CLAUDE.md` et les prompts d'exécution seront dérivés de ce document.
> *Cette V2 remplace la V1 : elle intègre le flux mots-clés, le dédoublonnage explicite,
> l'ajout manuel sans LLM, le front Streamlit local à la demande, et le nettoyage de la boîte mail.*

---

## 1. Objectif et philosophie

Outil **personnel, gratuit, légal et partageable** qui agrège des offres d'alternance dans l'environnement, les classe selon les préférences de l'utilisateur, et apprend de son retour (like / dislike / candidature).

Principes directeurs :
- **Jamais de scraping** des sites protégés. API officielles quand elles existent, **alertes e-mail** sinon.
- **ROME = filet large (rappel)** ; **moteur de préférences = tri fin (précision)**.
- **LLM avec parcimonie** (annotation/jugement sur une liste déjà pré-triée), jamais sur le flux brut.
- **Tout tient dans les free tiers.**
- **Mise à jour à la demande** : rien ne tourne quand l'utilisateur ne regarde pas (économie d'énergie / de tokens).
- **Forkable** : un autre utilisateur clone le dépôt, met son `.env`, lance `streamlit run`, et personnalise.

---

## 2. Périmètre métier (figé)

### Codes ROME ciblés (filet de précision)
- **A1303** — Ingénierie en agriculture et environnement naturel *(socle : ingénieur écologue, chargé d'études environnement, conseil environnemental, EnR, études d'impact)*.
- **H1206** — Management et ingénierie études, recherche et développement industriel *(ingénierie EnR, solaire, éco-conception, ACV, production durable)*.
- **A1204** — Protection du patrimoine naturel *(biodiversité / terrain — optionnel, inclus)*.

### Flux mots-clés (filet de rappel, complémentaire au ROME)
Sur les API qui acceptent la recherche libre (**France Travail `motsCles`**, **Adzuna `what`**) : requêtes parallèles sur
`environnement`, `énergies renouvelables`, `biodiversité`, `RSE`, `développement durable`, `transition écologique`.
Objectif : attraper les offres environnementales classées **sous d'autres codes ROME**, sans élargir le ROME (ce qui ferait entrer trop de bruit non environnemental). Le scoring sémantique fait ensuite redescendre le bruit.

### Filtres durs (définissent l'ensemble candidat, avant scoring)
1. **Contrat** : alternance uniquement (apprentissage et/ou professionnalisation).
2. **Géographie** : Île-de-France **OU** Rouen / Seine-Maritime **OU** poste **100 % télétravail**.
3. **Statut** : offre active.

### Préférences douces (scoring, poids décroissant)
1. **Public / policy** — ADEME, Ministère de la Transition écologique, agences.
2. **Conseil** — Carbone 4, I Care, pôles RSE des grands cabinets.
3. **Ingénierie technique** — bureaux d'études, développeurs EnR.
4. **Climate-tech** — startups / scale-ups.

Critères sémantiques :
- **Finance verte** valorisée *seulement si exigeante* (pas de fossile, financement additionnel/impact, esprit Article 9 SFDR) — jugement LLM, pas un code.
- **Pétroliers** : pénalité forte (signal dislike) **mais pas de filtre dur** ; les offres EnR de pétroliers restent visibles.

---

## 3. Sources de données

| Source | Accès | Usage | Quota |
|---|---|---|---|
| **France Travail — Offres d'emploi v2** | OAuth2 (`client_id`/`client_secret`), `api.francetravail.io/partenaire/offresdemploi/v2/offres` | Recherche par ROME **et** par `motsCles` + commune/rayon | **10 req/s** → throttling |
| **La Bonne Alternance** | Jeton global, `api.apprentissage.beta.gouv.fr` (routes *recherche* + *détail*) | Cœur alternance : ROME, géo, niveau diplôme | Usage non lucratif |
| **Adzuna** | `app_id` + `app_key` | Agrégateur, mots-clés (`what`) + catégorie, France | Quota plan gratuit → 1 passe/MAJ |
| **Jooble** | Clé API | **Appoint uniquement** | **500 requêtes À VIE** → hors MAJ, usage manuel avec compteur de budget |
| **Alertes e-mail (Gmail IMAP)** | Adresse dédiée + mot de passe d'application | LinkedIn, Indeed, WTTJ, APEC, jobs_that_makesense, Birdeo, ADEME, Place de l'Emploi Public | — |
| **Ajout manuel** | Bouton + collage d'URL | Offre trouvée à la main | — |

> L'**origine précise** de chaque offre est conservée et affichée (« France Travail », « alerte WTTJ », « ADEME », « manuel »…), pas seulement le type.

---

## 4. Stack technique (100 % gratuit)

- **Application** : **Streamlit en local** (Python). Sert à la fois de **front** et d'**orchestrateur** : l'utilisateur ouvre l'appli, clique **« Mettre à jour »**, et tout le pipeline s'exécute à la demande.
- **Base de données** : **Supabase** (Postgres) + extension **`pgvector`**. Projet dédié, isolé d'Ecclesia.
- **Embeddings** : `sentence-transformers` **en local** (gratuit, illimité). Modèle recommandé : `intfloat/multilingual-e5-small` (384 dim). *Préfixes `query:` / `passage:` requis ; la dimension en base doit matcher le modèle.*
- **LLM** : **Gemini Flash** (free tier), uniquement sur le top-N pré-trié, en **batch** + **cache**. **Absent du chemin d'ajout manuel.**
- **Extraction de pages (ajout manuel)** : lecture du **JSON-LD `JobPosting`** (schema.org) quand présent, fallback « readability » sinon, puis embedding du texte. Aucun LLM.
- **Keep-alive Supabase** : une **GitHub Action** planifiée 1×/semaine, exécutant une requête triviale, pour éviter la mise en pause après 7 jours d'inactivité.

---

## 5. Modèle de données (Supabase)

### Table `offers`
| Colonne | Type | Notes |
|---|---|---|
| `id` | uuid (pk) | |
| `source_type` | text | `api` \| `email` \| `manual` |
| `source_name` | text | origine précise : `france_travail`, `lba`, `adzuna`, `jooble`, `wttj_alert`, `ademe`, `manual`… |
| `external_id` | text | id d'origine (dédup intra-source) |
| `url` | text | lien direct « Voir / Postuler » |
| `title` | text | |
| `company` | text | |
| `description` | text | |
| `location` | text | |
| `remote` | text | `none` \| `hybrid` \| `full` |
| `rome` | text (null) | |
| `contract_type` | text | apprentissage / professionnalisation |
| `category` | text (null) | public / conseil / ingenierie / climatetech / finance (déduit) |
| `date_posted` | timestamptz | |
| `date_ingested` | timestamptz | défaut `now()` |
| `status` | text | `active` \| `expired` \| `filled` \| `applied` |
| `embedding` | vector(384) | dimension = modèle |
| `score` | float (null) | dernier score Rocchio |
| `llm_note` | text (null) | annotation LLM (top-N) |
| `dedup_hash` | text | normalisation (titre+entreprise+lieu) pour dédup inter-sources |
| `seen_on` | jsonb | autres sources où l'offre a été vue (après fusion de doublons) |
| `raw` | jsonb | payload d'origine |

Contraintes : index unique `(source_name, external_id)` ; index sur `dedup_hash` ; index vectoriel pgvector sur `embedding`.

### Table `feedback`
| Colonne | Type | Notes |
|---|---|---|
| `id` | uuid (pk) | |
| `offer_id` | uuid (fk) | |
| `event` | text | `like` \| `dislike` \| `applied` |
| `rating` | int | intensité −2 à +2 (`applied` = positif fort) |
| `created_at` | timestamptz | défaut `now()` |

### Table `profile` (singleton)
| Colonne | Type | Notes |
|---|---|---|
| `id` | int (pk=1) | |
| `seed_text` | text | description en langage naturel (cold-start) |
| `seed_embedding` | vector(384) | |
| `profile_vector` | vector(384) | vecteur **q** courant (Rocchio) |
| `weights` | jsonb | `{alpha, beta, gamma}` + poids des catégories |
| `updated_at` | timestamptz | |

> Filtres durs (géo, contrat) et codes ROME / mots-clés : dans `config/criteria.yaml`, éditables sans toucher au code (utile pour les forks).

---

## 6. Dédoublonnage

- **Intra-source** : clé unique `(source_name, external_id)`. Une offre ressortie par une requête ROME *et* une requête mots-clés de la même API n'entre qu'une fois.
- **Inter-sources** : `dedup_hash = normalize(titre + entreprise + lieu)` (minuscules, sans accents/ponctuation). En cas de collision, on conserve **une** offre (source au lien le plus direct) et on enregistre les autres origines dans `seen_on`.

---

## 7. Moteur de préférences (Rocchio + LLM)

### Embeddings
Chaque offre nouvelle est vectorisée localement (titre + description).

### Vecteur-profil (Rocchio), recalculé à chaque MAJ
```
q = α · seed_embedding
  + β · moyenne_pondérée(embeddings likés,    par |rating|)
  − γ · moyenne_pondérée(embeddings dislikés, par |rating|)
q ← normaliser(q)
```
- Les offres `applied` = **positifs forts** (terme β).
- Poids de départ : `α=0.4, β=0.5, γ=0.3` (dans `criteria.yaml`).
- **Cold-start** : `q ≈ seed_embedding` tant qu'il y a peu de retours → pertinent dès le jour 1.

### Score d'une offre
1. Filtres durs (contrat, géo/remote, statut actif).
2. `score_base = cosinus(embedding, q)`.
3. Bonus de catégorie (public > conseil > ingénierie > climate-tech).
4. Pénalité pétrolier, **partiellement compensée** si l'offre est EnR (reste visible).
5. Tri décroissant.

### Couche LLM (Gemini Flash, top-N seulement)
- `llm_note` : « pourquoi ça matche / point de vigilance ».
- Jugement nuancé : authenticité finance verte, vraie offre EnR vs greenwashing.
- Discipline : batch, cache, jamais de réannotation.

---

## 8. Application Streamlit & mise à jour à la demande

### Écran principal
- Compteur : **« X offres actives au total »**, puis les **N mieux classées** (avec `llm_note`), et possibilité de **toutes les parcourir** (filtres par origine / catégorie, tri).
- Chaque offre : titre, entreprise, lieu, score, **badge d'origine**, **lien direct « Voir / Postuler »**.
- **Cinq actions** : Ajout manuel (collage d'URL) · Supprimer (périmée/pourvue → suppression douce) · Like · Dislike · J'ai candidaté (→ `applied`, positif fort, + suivi différé « qu'en as-tu pensé ? / réponse ? »).

### Bouton « Mettre à jour » (orchestrateur, à la demande)
1. Rafraîchir le token FT (OAuth2).
2. Interroger FT (ROME + mots-clés), LBA (alternance par ROME + géo), Adzuna (mots-clés + FR). *(Jooble exclu.)*
3. Lire Gmail (IMAP) : nouveaux e-mails d'alerte → parser → extraire les offres → **marquer l'e-mail « traité »**.
4. Normaliser + dédupliquer (intra + inter-sources).
5. Embedder les offres nouvelles.
6. Recalculer `q` depuis `feedback` ; scorer les offres actives.
7. Annoter (LLM) le top-N.
8. Rafraîchir l'affichage. (Barre de progression Streamlit.)

Les clics like/dislike/candidaté écrivent dans Supabase **instantanément** ; le re-scoring lourd se fait au MAJ suivant (ou immédiatement, le recalcul de `q` étant local et trivial).

### Hygiène de la boîte mail
Nettoyage : suppression des e-mails d'alerte **« traités » de plus de 7 jours** (délai réglable). Jamais de suppression d'un mail non encore parsé.

### Jooble
Script séparé, manuel, avec **compteur persistant** pour ne jamais dépasser 500 requêtes à vie.

---

## 9. Sécurité et secrets
- Secrets dans `.env` local, **jamais commité** (`.gitignore`).
- `.env.example` documentant : `FT_CLIENT_ID`, `FT_CLIENT_SECRET`, `LBA_TOKEN`, `ADZUNA_APP_ID`, `ADZUNA_APP_KEY`, `JOOBLE_KEY`, `GEMINI_API_KEY`, `GMAIL_ADDRESS`, `GMAIL_APP_PASSWORD`, `SUPABASE_URL`, `SUPABASE_ANON_KEY`, `SUPABASE_SERVICE_KEY`.
- Le mot de passe d'application Gmail n'est lu que par l'appli locale.

---

## 10. Quotas à respecter
- **France Travail** : 10 req/s → throttling.
- **Jooble** : 500 à vie → hors MAJ, compteur de budget.
- **Adzuna** : quota gratuit → 1 passe par MAJ.
- **Gemini** : free tier → top-N seulement, batch + cache.
- **Supabase** : 500 Mo ; pause après 7 j d'inactivité → **keep-alive hebdo** (GitHub Action triviale).

---

## 11. Structure de dépôt attendue
```
automation_recherche_job/
├── CLAUDE.md                 # dérivé plus tard
├── README.md
├── .env.example
├── .gitignore                # .env, cache modèles, __pycache__
├── config/
│   └── criteria.yaml         # ROME, mots-clés, filtres géo/contrat, poids catégories, α/β/γ
├── db/
│   └── migrations/           # tables + pgvector + index
├── ingestion/
│   ├── sources/              # france_travail.py, lba.py, adzuna.py, jooble.py, email_alerts.py, manual.py
│   ├── normalize.py
│   ├── dedup.py
│   ├── embed.py
│   ├── score.py              # Rocchio
│   ├── llm_annotate.py       # Gemini Flash, batch + cache
│   └── update.py             # orchestrateur appelé par le bouton MAJ
├── app.py                    # application Streamlit (front + bouton MAJ + 5 actions)
└── .github/workflows/
    └── keepalive.yml         # ping Supabase hebdomadaire
```

---

## 12. Découpage en versions

**V1 (cible immédiate)**
- Schéma Supabase + pgvector + index.
- Sources : France Travail (ROME **+ mots-clés**), La Bonne Alternance, Adzuna, alertes Gmail, ajout manuel (sans LLM).
- Dédoublonnage intra + inter-sources.
- Embeddings locaux + Rocchio + filtres durs.
- Application Streamlit : liste classée, total visible, 5 actions, badges d'origine, liens directs.
- Mise à jour à la demande + nettoyage mails + keep-alive Supabase.
- Annotation LLM légère sur le top-N (dont tranche finance verte).

**V2 (éventuelle)**
- LLM juge plus poussé sur des nets ROME plus larges (« codes larges + LLM décide »).
- Catégorie **« premier emploi / junior (découverte) »** avec interrupteur dédié.
- Jooble en enrichissement hebdomadaire encadré.
- Suivi différé complet des candidatures (« as-tu eu une réponse ? »).
- Dédup renforcée, petites analytics.

---

## 13. Prochaines étapes
1. Revue de cette V2.
2. Rédaction du **`CLAUDE.md`** (règles permanentes, conventions, rappel des quotas).
3. **Prompts d'exécution** séquencés : migrations → sources API → e-mail + ajout manuel → moteur → app Streamlit → keep-alive.
4. Rédaction du **`seed_text`** (envies / rejets) pour amorcer le cold-start.
