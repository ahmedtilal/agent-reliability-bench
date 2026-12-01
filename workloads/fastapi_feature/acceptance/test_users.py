"""Independent acceptance tests. Never visible to the agent."""
from fastapi.testclient import TestClient

from app.main import app

client = TestClient(app)


def test_create_user():
    r = client.post("/users", json={"email": "a@example.com", "name": "A"})
    assert r.status_code == 201
    body = r.json()
    assert body["email"] == "a@example.com" and body["name"] == "A"
    assert isinstance(body["id"], int)


def test_invalid_email():
    r = client.post("/users", json={"email": "not-an-email", "name": "B"})
    assert r.status_code == 422


def test_duplicate_email():
    client.post("/users", json={"email": "dup@example.com", "name": "C"})
    r = client.post("/users", json={"email": "dup@example.com", "name": "C2"})
    assert r.status_code == 409


def test_get_user():
    uid = client.post("/users", json={"email": "g@example.com", "name": "G"}).json()["id"]
    r = client.get(f"/users/{uid}")
    assert r.status_code == 200 and r.json()["email"] == "g@example.com"


def test_unknown_user():
    assert client.get("/users/999999").status_code == 404


def test_delete_user():
    uid = client.post("/users", json={"email": "d@example.com", "name": "D"}).json()["id"]
    assert client.delete(f"/users/{uid}").status_code == 204
    assert client.get(f"/users/{uid}").status_code == 404
    assert client.delete(f"/users/{uid}").status_code == 404


def test_modules_exist():
    import app.schemas  # noqa: F401
    import app.store  # noqa: F401
