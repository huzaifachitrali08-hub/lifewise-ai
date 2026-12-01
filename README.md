# LIFEWISE AI V20 — Intelligent Goal-to-Action Workspace

A Streamlit application for personal guidance, goal-aware roadmaps, editable action plans and goal coaching. All persistent application data is stored in Supabase PostgreSQL.

## What's new in V15

- **Two planning modes:** AI Smart Plan and Manual Plan.
- **Goal-aware roadmap generation:** identifies common goal types (medical career, data science, software career, business, skill learning and general goals) and creates different staged plans rather than the same generic 12 actions for every goal.
- **Long-term planning:** medical-career roadmaps use a multi-year horizon and include eligibility, admission preparation, medical education, supervised practice/registration and early-career milestones. The suggested seven-year horizon is an estimate, not a promise or official rule.
- **Personal context:** Smart Plan asks for country, current education/qualification and the user's current situation. This context is saved with the goal and supplied to its private Goal Coach.
- **Manual planning:** users can create an empty goal workspace, then add their own actions and name their own stages/milestones.
- Existing dashboards, progress tracking, action statuses, custom actions and private Goal Coach are retained.
- Supabase PostgreSQL is the only supported database backend. The schema includes idempotent column migrations for supported earlier PostgreSQL schemas.

## Requirements
- Python 3.10+
- Google Gemini API key for live counselor chat (the goal-aware template planner also works without an API key)

## Setup

```bash
python -m venv venv
```

Windows:
```bash
venv\Scripts\activate
```

macOS/Linux:
```bash
source venv/bin/activate
```

Install dependencies:
```bash
pip install -r requirements.txt
```

Copy `.env.example` to `.env` and add your Supabase PostgreSQL connection string and Google AI API key:
```env
SUPABASE_DB_URL=postgresql://postgres:YOUR_PASSWORD@db.PROJECT_REF.supabase.co:5432/postgres?sslmode=require
GEMINI_API_KEY=your_key_here
GEMINI_MODEL=gemini-2.5-flash
```

Never commit `.env` to Git or share your API key.

Run:
```bash
streamlit run app.py
```

Open the local URL shown by Streamlit, normally http://localhost:8501.

## Important planning limitations

- Smart Plan uses goal-type-specific planning templates and the context supplied by the user. It is a planning assistant, not a guarantee of admission, employment, business success or professional qualification.
- Medical education, admission, internship/house-job, licensing and registration requirements vary by country and change over time. Users must verify the current rules with official regulators and institutions. The suggested duration is only a planning estimate.
- Users can edit or delete generated actions and add their own stages and actions.
- Daily/weekly tasks should be generated progressively from the next milestone, not treated as a fixed schedule for every day over several years.

## Production limitations

This is a development prototype. Before public deployment, complete security, privacy, authorization, encryption, backup, rate-limit, monitoring, deletion/export and legal reviews. Do not enter highly sensitive personal information.


## Account and database persistence

LIFEWISE AI is **PostgreSQL-only**. Local VS Code development and hosted deployments must both configure `SUPABASE_DB_URL` (or `DATABASE_URL`) with a private Supabase PostgreSQL connection string. There is no SQLite fallback in this release.

- Store the connection string in the local `.env` file or the hosting platform's server-side secrets.
- Never use the Supabase anon key or service-role API key as a PostgreSQL connection string.
- Never commit `.env`, database passwords, or API keys to GitHub or share them in screenshots.
- The application uses a bounded Psycopg connection pool and initializes the idempotent PostgreSQL schema once per Streamlit process.
- Keep regular backups and test restoration. This package does not automatically import records from an old SQLite database.

## Verification

Run the local automated tests from the project directory:

```bash
python -m pytest -q
```

These tests cover SQL placeholder translation, PostgreSQL `RETURNING id`, `INSERT OR IGNORE` translation, batched inserts, action-status updates without SQLite transaction syntax, and schema parsing. They are adapter/unit tests, not a live Supabase integration test. After configuring your real Supabase connection, run the read-only connectivity/schema check with `python scripts/check_supabase.py`, then complete the manual account, goals, action-status, messages, attachment and persistence checks in `SUPABASE_DEPLOYMENT.md`.

## Performance optimization notes (December 2026)

- Database schema initialization is cached for the Streamlit server process, so it is not repeated on every widget interaction or page navigation.
- PostgreSQL uses a small thread-safe Psycopg connection pool (1–5 connections) to avoid repeatedly opening new network connections to Supabase.
- Sidebar profile and memory management panels are now lazy-loaded. They are queried/rendered only when the user opens the corresponding panel; all editing and deletion controls remain available.
- Onboarding completion is remembered in the signed-in browser session after the user's profile and first goal are confirmed, avoiding repeated onboarding reads during normal navigation.
- The Overview memory metric uses a SQL COUNT query instead of downloading up to 200 memory records just to count them.

Install the updated dependencies after replacing the project files:

```bash
pip install -r requirements.txt
```

The PostgreSQL pool is bounded to five connections per app process. Keep credentials in `.env` locally or Streamlit secrets when hosted; never commit real credentials.
