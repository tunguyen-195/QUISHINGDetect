from hashlib import sha256
from io import BytesIO
import json
from secrets import token_urlsafe
from urllib.parse import urlsplit

from fastapi.testclient import TestClient
import numpy as np
import pytest
import qrcode
from xgboost import DMatrix, train

from apps.fastapi_scanner.database import bootstrap_admin
from apps.fastapi_scanner.main import app
from apps.fastapi_scanner.mobile_demo import app as mobile
from apps.fastapi_scanner.model import ModelPackageError, shape_features


@pytest.fixture
def bundle(tmp_path, monkeypatch):
    monkeypatch.setenv("QUISHING_MODE", "static_risk")
    monkeypatch.setenv("QUISHING_MODEL_DIR", str(tmp_path))
    monkeypatch.setenv("QUISHING_DB_PATH", str(tmp_path / "scanner.sqlite3"))
    vocab = [{"budget": 1, "vocabulary": {"xyz": 0}, "idf": [1.0]}] * 3
    (tmp_path / "components.json").write_text(json.dumps({
        "vectorizers": vocab, "coefficients": [0.0, 0.0, 0.0], "intercept": 0.0,
    }), encoding="utf-8")
    sample = "https://example.org/"
    features = len(shape_features(sample, urlsplit(sample)))
    matrix = DMatrix(np.zeros((2, features), dtype=np.float32), label=[0, 1], nthread=1)
    shape = train({"objective": "binary:logistic", "base_score": 0.5, "nthread": 1}, matrix, num_boost_round=1)
    shape.save_model(tmp_path / "shape.ubj")
    artifacts = {}
    for name in ("components.json", "shape.ubj"):
        content = (tmp_path / name).read_bytes()
        artifacts[f"models/scanner/{name}"] = {"sha256": sha256(content).hexdigest(), "bytes": len(content)}
    (tmp_path / "manifest.json").write_text(json.dumps({
        "schema": "qr-model-release-v1", "format": "url-components-and-shape-v1",
        "model_id": "synthetic-model", "model_version": "1", "threshold": 0.5, "artifacts": artifacts,
    }), encoding="utf-8")
    return tmp_path


def test_model_score_and_abstention_agree_across_api_and_mobile(bundle):
    password = token_urlsafe(24)
    bootstrap_admin("fixture-admin", password)
    with TestClient(mobile, base_url="http://localhost") as preview, TestClient(app, base_url="http://localhost") as api:
        for client in (api, preview):
            info = client.get("/health").json()
            assert (info["mode"], info["model_id"], info["model_version"], info["threshold"]) == (
                "static_risk", "synthetic-model", "1", 0.5,
            )
        login = api.post("/auth/login", json={"username": "fixture-admin", "password": password})
        headers = {"Authorization": "Bearer " + login.json()["access_token"]}
        for payload, status, score in [("https://example.org/xyz", "elevated_risk", 0.5),
                                       ("WIFI:T:WPA;S:test;P:sample-only;;", "non_web", None)]:
            image = BytesIO()
            qrcode.make(payload).save(image, format="PNG")
            files = {"file": ("qr.png", image.getvalue(), "image/png")}
            result = api.post("/predict", headers=headers, files=files).json()
            result.pop("history_id")
            assert result == preview.post("/predict", files=files).json()
            assert (result["status"], result["risk_score"]) == (status, score)


@pytest.mark.parametrize("failure", ["missing", "changed", "invalid_components", "unknown_mode"])
def test_explicit_model_mode_refuses_invalid_configuration(bundle, monkeypatch, failure):
    if failure == "missing":
        (bundle / "manifest.json").unlink()
    elif failure == "changed":
        artifact = bundle / "shape.ubj"
        valid = artifact.read_bytes()
        artifact.write_bytes(bytes([valid[0] ^ 1]) + valid[1:])
    elif failure == "invalid_components":
        artifact = bundle / "components.json"
        linear = json.loads(artifact.read_bytes())
        linear["vectorizers"][0]["vocabulary"]["xyz"] = 2
        invalid = json.dumps(linear).encode("utf-8")
        artifact.write_bytes(invalid)
        manifest = bundle / "manifest.json"
        data = json.loads(manifest.read_bytes())
        data["artifacts"]["models/scanner/components.json"] = {
            "sha256": sha256(invalid).hexdigest(), "bytes": len(invalid),
        }
        manifest.write_text(json.dumps(data), encoding="utf-8")
    else:
        monkeypatch.setenv("QUISHING_MODE", "unknown")
    with pytest.raises(ModelPackageError):
        with TestClient(mobile, base_url="http://localhost"):
            pytest.fail("Invalid risk mode was accepted")
