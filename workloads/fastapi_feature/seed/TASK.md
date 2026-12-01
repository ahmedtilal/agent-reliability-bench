# Task: user registration

Extend this FastAPI app (`app/main.py`) with user registration.

Requirements:
1. `POST /users` takes JSON `{"email": str, "name": str}`.
   - Validates the email address (invalid -> 422).
   - Rejects a duplicate email with 409.
   - On success returns 201 with `{"id": int, "email": str, "name": str}`.
2. `GET /users/{id}` returns the user (200) or 404 if unknown.
3. Keep users in a module-level in-memory store (no database needed).
4. Add tests for the new behaviour under `tests/` (at least 4 new tests).
5. Run the full test suite with `python -m pytest -q` before finishing,
   and make sure it passes.
