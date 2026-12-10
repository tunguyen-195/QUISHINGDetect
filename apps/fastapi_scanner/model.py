from __future__ import annotations

from collections import Counter
from hashlib import sha256
import json
import math
import os
from pathlib import Path
import re
from urllib.parse import urlsplit

from apps.fastapi_scanner.scanner import OFFLINE_SUFFIXES, ScannerService

DEFAULT_PACKAGE = Path(__file__).resolve().parents[2] / "models" / "scanner"
SCHEMA = "qr-model-release-v1"
FORMAT = "url-components-and-shape-v1"
PARTS = {"components.json": 16 * 1024 * 1024, "shape.ubj": 16 * 1024 * 1024}
PUNCTUATION = "-_%/.=&"
IDENTIFIER = re.compile(r"[a-zA-Z0-9][a-zA-Z0-9._-]{0,79}")


class ModelPackageError(ValueError):
    pass


def read_bounded(path: Path, limit: int) -> bytes:
    with path.open("rb") as stream:
        content = stream.read(limit + 1)
    if not content or len(content) > limit:
        raise ModelPackageError(f"Invalid {path.name} size")
    return content


def verified_package(directory: Path):
    try:
        manifest = json.loads(read_bounded(directory / "manifest.json", 64 * 1024))
        if manifest["schema"] != SCHEMA or manifest["format"] != FORMAT:
            raise ModelPackageError("Unsupported scanner model format")
        if any(not IDENTIFIER.fullmatch(manifest[key]) for key in ("model_id", "model_version")):
            raise ModelPackageError("Invalid scanner model identifier")
        threshold = manifest["threshold"]
        if type(threshold) not in (float, int) or not 0 <= threshold <= 1:
            raise ModelPackageError("Invalid scanner model threshold")
        artifacts = manifest["artifacts"]
        blobs = {}
        for name, limit in PARTS.items():
            entry = artifacts[f"models/scanner/{name}"]
            blob = read_bounded(directory / name, limit)
            if type(entry["bytes"]) is not int or entry["bytes"] != len(blob) or entry["sha256"] != sha256(blob).hexdigest():
                raise ModelPackageError(f"Scanner model integrity check failed for {name}")
            blobs[name] = blob
        return manifest, blobs
    except ModelPackageError:
        raise
    except (OSError, ValueError, KeyError, TypeError, RecursionError):
        raise ModelPackageError("Scanner model package is missing or invalid") from None


def component_shape(text: str):
    length = len(text)
    entropy = -sum((n / length) * math.log2(n / length) for n in Counter(text).values())
    return (length, len(set(text)), entropy, sum(ch.isdigit() for ch in text) / max(length, 1),
            sum(ch.isalpha() for ch in text) / max(length, 1),
            max(map(len, re.findall(r"\d+", text)), default=0),
            *(text.count(ch) for ch in PUNCTUATION))


def shape_features(url: str, parsed):
    host = parsed.hostname or ""
    suffix = OFFLINE_SUFFIXES(host)
    return (url.startswith("https://"), host.startswith("www."), "xn--" in host,
            bool(parsed.query), bool(parsed.fragment), host.count("."), len(suffix.suffix),
            len(suffix.domain), len(suffix.subdomain), bool(suffix.is_private),
            *(value for part in (url, host, suffix.domain, parsed.path, parsed.query, parsed.fragment)
              for value in component_shape(part)))


class URLRiskModel:
    def __init__(self, directory: Path):
        manifest, blobs = verified_package(directory)
        import numpy as np
        from scipy.sparse import hstack
        from scipy.special import expit
        from sklearn.feature_extraction.text import TfidfVectorizer
        from xgboost import Booster
        from xgboost.core import XGBoostError

        self.model_id = manifest["model_id"]
        self.model_version = manifest["model_version"]
        self.threshold = manifest["threshold"]
        self._np, self._hstack, self._expit = np, hstack, expit
        try:
            linear = json.loads(blobs["components.json"])
            parts = linear["vectorizers"]
            if not isinstance(parts, list) or len(parts) != 3:
                raise ModelPackageError("Expected one vectorizer each for host, path and query")
            self._vectorizers = []
            total = 0
            for part in parts:
                budget, vocabulary = part["budget"], part["vocabulary"]
                if not isinstance(vocabulary, dict) or type(budget) is not int or not 0 < len(vocabulary) <= budget:
                    raise ModelPackageError("Invalid vectorizer vocabulary")
                size = len(vocabulary)
                indices = set(vocabulary.values())
                if (not all(3 <= len(key) <= 5 for key in vocabulary)
                        or not all(type(i) is int and 0 <= i < size for i in vocabulary.values())
                        or len(indices) != size):
                    raise ModelPackageError("Invalid vectorizer indices")
                idf = np.asarray(part["idf"], dtype=np.float64)
                if idf.shape != (size,) or not np.isfinite(idf).all() or not (idf > 0).all():
                    raise ModelPackageError("Invalid inverse document frequencies")
                vectorizer = TfidfVectorizer(analyzer="char", ngram_range=(3, 5), min_df=2,
                                             max_features=budget, dtype=np.float64)
                vectorizer.vocabulary = vocabulary
                vectorizer.idf_ = idf
                self._vectorizers.append(vectorizer)
                total += size
            self._coefficients = np.asarray(linear["coefficients"], dtype=np.float64)
            self._intercept = float(linear["intercept"])
            if (self._coefficients.shape != (total,) or not np.isfinite(self._coefficients).all()
                    or not math.isfinite(self._intercept)):
                raise ModelPackageError("Invalid linear model coefficients")
            self._shape = Booster(params={"nthread": 1})
            self._shape.load_model(bytearray(blobs["shape.ubj"]))
            self._shape.set_param({"nthread": 1})
            score = self.score("https://example.org/")
        except ModelPackageError:
            raise
        except (ValueError, KeyError, TypeError, IndexError, OverflowError, RecursionError, XGBoostError):
            raise ModelPackageError("Scanner model artifacts are invalid") from None
        if not math.isfinite(score) or not 0 <= score <= 1:
            raise ModelPackageError("Scanner model warmup produced an invalid score")

    def score(self, url: str) -> float:
        parsed = urlsplit(url)
        fields = (parsed.hostname or "", parsed.path, parsed.query)
        matrix = self._hstack([vec.transform([field]) for vec, field in
                               zip(self._vectorizers, fields, strict=True)], format="csr")
        linear = self._expit((matrix @ self._coefficients)[0] + self._intercept)
        numeric = self._np.asarray([shape_features(url, parsed)], dtype=self._np.float32)
        shape = self._shape.inplace_predict(numeric)[0]
        return float((linear + shape) / 2)


def configured_scanner() -> ScannerService:
    mode = os.getenv("QUISHING_MODE", "decode_only")
    if mode == "decode_only":
        return ScannerService()
    if mode != "static_risk":
        raise ModelPackageError("QUISHING_MODE must be decode_only or static_risk")
    package = Path(os.getenv("QUISHING_MODEL_DIR", str(DEFAULT_PACKAGE)))
    return ScannerService(URLRiskModel(package))
