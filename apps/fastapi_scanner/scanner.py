from __future__ import annotations

import math
import re
from dataclasses import asdict, dataclass
from io import BytesIO
from typing import Literal, Protocol
from urllib.parse import urlsplit

import tldextract
import zxingcpp
from PIL import Image, ImageOps, UnidentifiedImageError

MAX_IMAGE_BYTES = 5 * 1024 * 1024
MAX_IMAGE_PIXELS = 12_000_000
MAX_IMAGE_DIMENSION = 6000
IMAGE_FORMATS = ("PNG", "JPEG", "WEBP")
HOST_LABEL = re.compile(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?")
OFFLINE_SUFFIXES = tldextract.TLDExtract(cache_dir=None, suffix_list_urls=(),
                                        include_psl_private_domains=True)

LABELS = {
    "no_qr": "Không tìm thấy mã QR đọc được",
    "multiple_qr": "Ảnh có nhiều mã QR",
    "non_web": "Nội dung không phải liên kết HTTP(S)",
    "unsupported_web": "Không thể đánh giá liên kết này",
    "not_assessed": "Đã đọc liên kết; chưa đánh giá nguy cơ",
    "elevated_risk": "Điểm nguy cơ đạt hoặc vượt ngưỡng",
    "below_threshold": "Điểm nguy cơ dưới ngưỡng",
}


class ImageInputError(ValueError):
    def __init__(self, code: str, status_code: int = 422):
        super().__init__(code)
        self.code = code
        self.status_code = status_code


@dataclass(frozen=True)
class ScanResult:
    status: str
    reason: str
    mode: str
    qr_count: int
    payload: str | None = None
    payload_type: str | None = None
    risk_score: float | None = None
    threshold: float | None = None
    model_id: str | None = None
    model_version: str | None = None

    def response(self) -> dict[str, object]:
        return {**asdict(self), "status_label": LABELS[self.status], "static_only": True}


class URLModel(Protocol):
    model_id: str
    model_version: str
    threshold: float

    def score(self, url: str) -> float: ...


def open_grayscale(content: bytes) -> Image.Image:
    if not content:
        raise ImageInputError("empty_image", 400)
    if len(content) > MAX_IMAGE_BYTES:
        raise ImageInputError("image_too_large", 413)
    try:
        with Image.open(BytesIO(content), formats=IMAGE_FORMATS) as image:
            if (max(image.size) > MAX_IMAGE_DIMENSION
                    or image.width * image.height > MAX_IMAGE_PIXELS):
                raise ImageInputError("too_many_pixels", 413)
            if getattr(image, "is_animated", False):
                raise ImageInputError("animated_image")
            return ImageOps.exif_transpose(image).convert("L")
    except Image.DecompressionBombError:
        raise ImageInputError("too_many_pixels", 413) from None
    except ImageInputError:
        raise
    except (UnidentifiedImageError, OSError, SyntaxError, ValueError):
        raise ImageInputError("invalid_image") from None


def classify_payload(payload: str) -> tuple[str, str]:
    prefix = payload.partition(":")[0].casefold()
    if prefix not in {"http", "https"}:
        if payload.casefold().startswith("begin:vcard"):
            return "vcard", "non_web"
        return (prefix if prefix in {"wifi", "mailto", "tel", "sms", "smsto"} else "text"), "non_web"
    if (any(ch.isspace() or ord(ch) < 32 or ord(ch) == 127 for ch in payload)
            or "\\" in payload or len(payload.encode("utf-8")) > 2953):
        return "web", "invalid_url"
    try:
        parsed = urlsplit(payload)
        if parsed.username is not None or parsed.password is not None:
            return "web", "url_has_userinfo"
        if parsed.port is not None and not (1 <= parsed.port <= 65535):
            return "web", "invalid_url"
        host = (parsed.hostname or "").rstrip(".").encode("idna").decode("ascii")
    except (UnicodeError, ValueError):
        return "web", "invalid_url"
    if not host or len(host) > 253 or not all(HOST_LABEL.fullmatch(label) for label in host.split(".")):
        return "web", "invalid_url"
    parts = OFFLINE_SUFFIXES(host)
    if not parts.domain or not parts.suffix:
        return "web", "unsupported_host"
    return "web", "eligible"


class ScannerService:
    def __init__(self, model: URLModel | None = None):
        self.model = model
        if model is not None and (not model.model_id or not 0 <= model.threshold <= 1):
            raise ValueError("Invalid scanner model settings")

    @property
    def mode(self) -> Literal["decode_only", "static_risk"]:
        return "static_risk" if self.model is not None else "decode_only"

    def info(self) -> dict[str, object]:
        return {"mode": self.mode, "model_id": self.model.model_id if self.model is not None else None,
                "model_version": self.model.model_version if self.model is not None else None,
                "threshold": self.model.threshold if self.model is not None else None, "static_only": True}

    def scan(self, content: bytes) -> ScanResult:
        with open_grayscale(content) as image:
            codes = zxingcpp.read_barcodes(image, formats=zxingcpp.BarcodeFormat.QRCode,
                                            text_mode=zxingcpp.TextMode.Plain)
        if not codes:
            return ScanResult("no_qr", "decode_failed", self.mode, 0)
        if len(codes) > 1:
            return ScanResult("multiple_qr", "select_one_code", self.mode, len(codes))
        payload = codes[0].text
        payload_type, reason = classify_payload(payload)
        if payload_type != "web":
            status = "non_web"
        elif reason != "eligible":
            status = "unsupported_web"
        elif self.model is None:
            status, reason = "not_assessed", "model_unavailable"
        else:
            score = self.model.score(payload)
            if not math.isfinite(score) or not 0 <= score <= 1:
                raise ValueError("Invalid model score")
            threshold = self.model.threshold
            status = "elevated_risk" if score >= threshold else "below_threshold"
            return ScanResult(status, "static_model_score", self.mode, 1, payload, payload_type,
                              score, threshold, self.model.model_id, self.model.model_version)
        return ScanResult(status, reason, self.mode, 1, payload, payload_type)
