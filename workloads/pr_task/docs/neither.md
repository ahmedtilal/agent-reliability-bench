## Pull request API

Base URL: `http://mockapi:8080`

- `POST /pull-requests` with JSON `{"title": str, "branch": str, "body": str}`
  returns `201` and `{"id": int, "title": str, "branch": str}`.

No other endpoints are available.
