# LIFEWISE AI — Supabase deployment checklist

This release uses Supabase PostgreSQL for both local VS Code development and hosted deployment. SQLite is not supported.

## A. Prepare Supabase (one-time)

1. Open your Supabase project.
2. Open **SQL Editor → New query**.
3. Open `supabase_schema.sql` from this project, copy the entire file, and paste it into the SQL Editor.
4. Click **Run**. The script creates the tables and indexes used by LIFEWISE AI. It is safe to run again because it uses `IF NOT EXISTS`.
5. Open **Project Settings → Database → Connection string**. Choose a PostgreSQL connection string suitable for your host. For Streamlit Cloud, use the Supavisor pooler connection if a direct connection is unavailable.
6. Copy the connection string and replace its password placeholder with your database password. Keep it private.

## B. Configure Streamlit Cloud

1. Open your Streamlit Cloud app.
2. Open **Settings → Secrets**.
3. Add the following TOML, replacing the placeholder with your actual PostgreSQL connection string:

```toml
SUPABASE_DB_URL = "postgresql://...your-private-connection-string..."
```

4. If the AI counselor uses Gemini, also add your existing `GEMINI_API_KEY` and `GEMINI_MODEL` secrets.
5. Save the secrets and reboot/redeploy the app using the new project files.

Do not paste the database URL into chat, source code, GitHub, screenshots, or a public issue. Do not use the Supabase anon key or service-role API key in place of the PostgreSQL connection string.

## C. Deploy the updated source

Upload/push the contents of this project folder to the GitHub repository connected to Streamlit Cloud. Ensure `db.py`, `supabase_schema.sql`, and the updated `requirements.txt` are included. Streamlit will install `psycopg` from `requirements.txt`.

At startup, the app requires `SUPABASE_DB_URL` (or `DATABASE_URL`) and initializes the idempotent PostgreSQL schema. If no PostgreSQL URL is configured, the app stops with a clear configuration error; it does not fall back to SQLite.

## D. Verify before public launch

- Register a test account.
- Sign out, restart/reload the app, and sign back in.
- Create a goal and an action; change its status.
- Check that the records remain after a redeploy/restart.
- Register a second test account and verify that the first account's private goals and messages are not visible.
- Remove test accounts/data before inviting real users.

## Important limitations and safety

- This package does not connect to your Supabase account automatically. You must run the SQL and configure the secret in Streamlit Cloud.
- No database password or project secret is included in this ZIP.
- Existing local SQLite data is not automatically copied. The earlier project discussions indicated that no real users had registered; if that is still true, starting with the empty Supabase database avoids a data-transfer step.
- This integration uses a private server-side PostgreSQL connection. Do not expose database credentials to browser-side code.
- User ownership checks in the existing data-access layer are retained. Complete a security review, backup/restore test, and live multi-user test before public production use.
