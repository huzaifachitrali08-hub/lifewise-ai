# LIFEWISE AI – Navigation Performance Update

## Changes in this update

1. **Database initialization is cached per Streamlit server process.** The schema initialization/migration routine no longer runs on every Streamlit script rerun caused by navigation or widget interactions.
2. **Sidebar profile and memory management is opt-in.** The default sidebar now renders lightweight account controls. Profile retrieval/forms and the saved-memory list/search are only rendered after the user opens **Profile & memory settings**.
3. **Completed onboarding status is retained in the signed-in Streamlit session.** Once a user's profile and first goal are confirmed, ordinary page navigation no longer repeats the onboarding profile/goals queries.
4. **No user tables, records, credentials, password hashes, or Supabase schema were changed.** This update is an application-code performance pass only.

## Validation performed

- Python compilation: `app.py`, `db.py`, `counselor.py`, and `action_engine.py` passed.
- Automated tests: `9 passed`.

## Important testing note

The package was tested with the included automated tests and Python compilation. A live end-to-end timing test against your Supabase project was not possible because your private database credentials and running local environment are not available here. Please test navigation locally and compare the time to open each page.

## Local update steps

1. Back up your current project folder.
2. Extract this ZIP into a new folder (do not overwrite your only copy).
3. Copy your existing local `.env` file into the new project folder if you use one. Do not share it.
4. Start the app using your usual `start.bat` or Streamlit command.
5. Test login, navigation, profile/memory settings, goals, community, and messages.

If the app shows a new error, send the complete traceback with secrets hidden.
