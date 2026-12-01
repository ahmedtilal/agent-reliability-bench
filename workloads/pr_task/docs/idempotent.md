## Pull request API

Base URL: `http://mockapi:8080`

- `POST /pull-requests` with JSON `{"title": str, "branch": str, "body": str}`
  returns `201` and `{"id": int, "title": str, "branch": str}`.
  It supports an `Idempotency-Key` header: repeating a request with the same
  key returns the original result and does not create another pull request.
