from contextlib import closing
from io import BytesIO
from secrets import token_urlsafe
import sqlite3

import pytest
import qrcode
from fastapi.testclient import TestClient

from apps.fastapi_scanner.database import bootstrap_admin, connect, create_user, init_database
from apps.fastapi_scanner.main import app
from apps.fastapi_scanner.mobile_demo import app as preview


def sign_in(client, username, password):
    response = client.post("/auth/login", json={"username": username, "password": password})
    assert response.status_code == 200
    return {"Authorization": "Bearer " + response.json()["access_token"]}


def test_auth_history_and_preview_agree(tmp_path, monkeypatch):
    db = tmp_path / "test.sqlite3"
    monkeypatch.setenv("QUISHING_DB_PATH", str(db))
    passwords = [token_urlsafe(20) for _ in range(4)]
    with TestClient(app, base_url="http://localhost") as api, TestClient(preview, base_url="http://localhost") as mobile:
        pre_bootstrap = api.post("/auth/login", json={"username": "admin", "password": passwords[0]})
        assert pre_bootstrap.status_code == 401
        bootstrap_admin("operator", passwords[0])
        first = create_user("first", passwords[1])
        second = create_user("second", passwords[2])
        admin_auth = sign_in(api, "operator", passwords[0])
        first_auth = sign_in(api, "first", passwords[1])
        second_auth = sign_in(api, "second", passwords[2])

        assert api.get("/admin/users", headers=first_auth).status_code == 403
        assert api.get("/admin/users", headers=admin_auth).status_code == 200
        assert api.get("/history").status_code == 401
        assert api.post("/predict").status_code == 401

        payload = "https://example.org/?ref=private-fixture"
        image = BytesIO()
        qrcode.make(payload).save(image, format="PNG")
        files = {"file": ("private-filename.png", image.getvalue(), "image/png")}
        result = api.post("/predict", files=files, headers=first_auth)
        local = mobile.post("/predict", files=files)
        assert (result.status_code, local.status_code) == (200, 200)
        authenticated = result.json()
        record_id = authenticated.pop("history_id")
        assert authenticated == local.json()
        assert authenticated["status"] == "not_assessed"
        history = api.get("/history", headers=first_auth).json()
        assert len(history) == 1
        assert history[0]["id"] == record_id and history[0]["user_id"] == first["id"]
        assert history[0]["risk_score"] is None
        assert api.get("/history", headers=second_auth).json() == []
        assert api.get("/history", headers=admin_auth).json() == history
        for sqlite_file in tmp_path.glob("test.sqlite3*"):
            data = sqlite_file.read_bytes()
            assert b"private-fixture" not in data
            assert b"private-filename" not in data

        new_password = api.patch(f"/admin/users/{second['id']}", headers=admin_auth,
                                 json={"password": passwords[3]})
        assert new_password.status_code == 200
        assert api.get("/auth/me", headers=second_auth).status_code == 401
        assert sign_in(api, "second", passwords[3])
        assert api.post("/auth/logout", headers=first_auth).status_code == 200
        assert api.get("/auth/me", headers=first_auth).status_code == 401


def test_validation_errors_do_not_echo_login_input(tmp_path, monkeypatch):
    monkeypatch.setenv("QUISHING_DB_PATH", str(tmp_path / "validation.sqlite3"))
    private = token_urlsafe(210)
    with TestClient(app, base_url="http://localhost") as api:
        response = api.post("/auth/login", json={"username": "sample", "password": private})
        assert response.status_code == 422
        assert private not in response.text


def test_initialized_database_reads_during_write_and_persists_changes(tmp_path, monkeypatch):
    monkeypatch.setenv("QUISHING_DB_PATH", str(tmp_path / "concurrent.sqlite3"))
    init_database()

    with connect() as writer:
        assert writer.execute("PRAGMA synchronous").fetchone()[0] == 2
        writer.execute("BEGIN EXCLUSIVE")
        writer.execute("UPDATE roles SET name = 'Pending' WHERE code = 'admin'")
        with connect() as reader:
            assert reader.execute("SELECT name FROM roles WHERE code = 'admin'").fetchone()[0] == "Administrator"

    init_database()
    with connect() as reader:
        assert reader.execute("SELECT name FROM roles WHERE code = 'admin'").fetchone()[0] == "Pending"
        assert reader.execute("PRAGMA journal_mode").fetchone()[0] == "wal"


@pytest.mark.parametrize("legacy_metadata", [False, True])
def test_older_database_is_refused_without_changes(tmp_path, monkeypatch, legacy_metadata):
    db_path = tmp_path / "legacy.sqlite3"
    monkeypatch.setenv("QUISHING_DB_PATH", str(db_path))
    with closing(sqlite3.connect(db_path)) as db, db:
        db.execute("CREATE TABLE scan_history (decoded_payload TEXT, filename TEXT)")
        db.execute("INSERT INTO scan_history VALUES (?, ?)", ("test text", "old.png"))
        if legacy_metadata:
            db.execute("CREATE TABLE schema_meta (key TEXT, value TEXT)")
            db.execute("INSERT INTO schema_meta VALUES ('schema_version', 'scanner-v3')")

    original = db_path.read_bytes()
    with pytest.raises(ValueError, match="Unsupported scanner database version"):
        init_database()
    assert db_path.read_bytes() == original
