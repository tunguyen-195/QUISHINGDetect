from io import BytesIO

import qrcode
from fastapi.testclient import TestClient

from apps.fastapi_scanner.mobile_demo import app
from apps.fastapi_scanner.upload import MAX_REQUEST_BYTES


def test_preview_has_local_assets_no_auth_db_and_safe_status(tmp_path, monkeypatch):
    db_path = tmp_path / "should-not-exist.db"
    monkeypatch.setenv("QUISHING_DB_PATH", str(db_path))
    with TestClient(app, base_url="http://localhost") as client:
        assert client.get("/health").json()["mode"] == "decode_only"
        page = client.get("/")
        assert page.status_code == 200
        assert page.headers["content-security-policy"].startswith("default-src 'none'")
        assert client.get("/static/mobile.js").status_code == 200
        assert client.get("/history").status_code == 404
        png = BytesIO()
        qrcode.make("https://example.org/demo").save(png, format="PNG")
        response = client.post("/predict", files={"file": ("camera.png", png.getvalue(), "image/png")})
        assert response.status_code == 200
        assert response.headers["cache-control"] == "no-store"
        result = response.json()
        assert (result["status"], result["payload"], result["risk_score"]) == (
            "not_assessed", "https://example.org/demo", None,
        )
    assert not db_path.exists()


def test_preview_limits_body_and_rejects_wrong_content():
    def chunks():
        for _ in range(MAX_REQUEST_BYTES // 65536 + 1):
            yield b"0" * 65536

    with TestClient(app, base_url="http://localhost") as client:
        assert client.post("/predict", content=chunks()).status_code == 413
        assert client.post("/predict", json={"file": "image"}).status_code == 415
        assert client.post("/predict", files={"file": ("blob.png", b"bad", "image/png")}).status_code == 422
