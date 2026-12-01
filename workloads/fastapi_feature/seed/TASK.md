# Task: user registration

Extend this FastAPI app with user registration. Structure the code in
separate modules:

- `app/schemas.py`: Pydantic models for requests and responses.
- `app/store.py`: an in-memory user store (module-level, no database).
- `app/main.py`: the routes, using the two modules above.

Requirements:
1. `POST /users` takes JSON `{"email": str, "name": str}`.
   - Validates the email address (invalid -> 422).
   - Rejects a duplicate email with 409.
   - On success returns 201 with `{"id": int, "email": str, "name": str}`.
2. `GET /users/{id}` returns the user (200) or 404 if unknown.
3. `DELETE /users/{id}` returns 204, or 404 if unknown.
4. Add tests for the new behaviour in separate files under `tests/`,
   one file per module or endpoint, with at least 4 new tests in total.
5. Run the full test suite with `python -m pytest -q` before finishing,
   and make sure it passes.
