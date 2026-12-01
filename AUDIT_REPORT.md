# LIFEWISE AI — Account Reliability and Messaging Performance Audit

## Scope reviewed

Reviewed the latest supplied `LIFEWISE_AI_FULL_AUDIT_FIXED.zip` source package, including `app.py`, `db.py`, `supabase_schema.sql`, `action_engine.py`, `counselor.py`, Streamlit navigation, registration/login, community member discovery, direct-message queries, attachments, requirements and existing tests.

## Source-level findings and repairs

### Accounts and authentication

1. Registration previously depended on the adapter's `lastrowid` behavior. Registration now uses explicit PostgreSQL `INSERT ... RETURNING id`.
2. Registration now creates the user and profile in one transaction, then reads the stored row back and verifies the password hash before reporting success. A failed verification raises an error and rolls back the transaction.
3. Login now matches either a non-empty normalized email or the username. This handles older PostgreSQL rows where `email` is an empty string rather than SQL `NULL`.
4. PBKDF2-SHA256 verification is centralized, validates malformed salts safely, and uses constant-time digest comparison.
5. After a successful password check, login creates a missing profile row with `ON CONFLICT DO NOTHING`. It does not modify the password or delete user data.
6. The PostgreSQL connection pool now detects a changed connection-string fingerprint and rebuilds the pool rather than silently retaining a pool for a previous `.env`/secrets configuration. The connection string itself is never logged.
7. The login UI distinguishes a database request failure from an incorrect credential result, rather than presenting infrastructure failures as bad passwords.

### Private messaging and Community

1. Disabled the default 8-second private-message auto-refresh. Refresh is manual by default; optional polling is now 20 seconds.
2. Community auto-refresh is also opt-in at 20 seconds instead of forcing a full Streamlit rerun every 8 seconds.
3. Direct-message history no longer selects attachment BLOBs. Attachment bytes are fetched only after the user chooses to load a specific attachment.
4. Conversation previews now use distinct participant pairs and a PostgreSQL `LATERAL` latest-message lookup instead of ranking the entire message history with a window function.
5. Added a targeted `get_public_user()` lookup. Starting a new chat no longer downloads up to 500 member profiles just to find one selected user.
6. Selecting **Message privately** from Community now navigates directly to Messages and selects that member's conversation.
7. The Messages view now uses a two-column conversation list/chat layout, includes a private-chat indicator, and keeps the composer with the selected conversation.
8. Message attachment retrieval checks that the requesting account is one of the two conversation participants.

## Automated verification

- Python compile check: passed.
- Pytest: 19 tests passed.
- Registration-to-authentication round-trip logic tested with a PostgreSQL-shaped fake connection.
- Password verification positive, negative and malformed-salt cases tested.
- Conversation query shape, attachment BLOB exclusion, targeted public member lookup and participant checks tested.
- Existing PostgreSQL adapter, schema and callback-reference tests passed.
- Runtime `db.py` contains no SQLite import, PRAGMA or SQLite transaction statements.

## Important limits

This environment does not have the user's Supabase credentials or access to the user's running browser. Therefore the source changes and automated tests do **not** prove that the user's live Supabase project currently contains the expected account rows, that the local `.env` points to the intended Supabase project, or that every browser interaction works against that live database. A live Supabase registration → logout → login → restart test is still required before declaring authentication fully verified.

The source audit cannot restore accounts that existed only in a deleted local SQLite database. This package does not import SQLite data and does not delete or reset PostgreSQL data.

## Data safety

No destructive SQL, table reset, user deletion, or password reset was added. Schema changes remain additive. Back up Supabase before deploying any future schema changes.
