from io import BytesIO

import pytest
import qrcode
from PIL import Image

from apps.fastapi_scanner.scanner import MAX_IMAGE_BYTES, ImageInputError, ScannerService


def image_bytes(image):
    stream = BytesIO()
    image.save(stream, format="PNG")
    return stream.getvalue()


def qr(payload):
    return qrcode.make(payload).convert("RGB")


class ModelProbe:
    model_id = "test-fixture"
    model_version = "1"
    threshold = 0.7

    def __init__(self, value=0.7):
        self.value = value
        self.calls = []

    def score(self, url):
        self.calls.append(url)
        return self.value


@pytest.mark.parametrize(("text", "expected_type", "status", "reason"), [
    ("Sản phẩm kiểm thử", "text", "non_web", "non_web"),
    ("WIFI:T:WPA;S:Fixture;P:sample-only;;", "wifi", "non_web", "non_web"),
    ("BEGIN:VCARD\nFN:Test\nEND:VCARD", "vcard", "non_web", "non_web"),
    ("mailto:reader@example.org", "mailto", "non_web", "non_web"),
    ("sms:123", "sms", "non_web", "non_web"),
    ("https://site.invalid/a", "web", "unsupported_web", "unsupported_host"),
    ("http://127.0.0.1", "web", "unsupported_web", "unsupported_host"),
    ("https://example.org:0", "web", "unsupported_web", "invalid_url"),
    ("https://name@example.org", "web", "unsupported_web", "url_has_userinfo"),
])
def test_payload_policy_abstains_before_model(text, expected_type, status, reason):
    model = ModelProbe()
    result = ScannerService(model).scan(image_bytes(qr(text)))
    assert (result.payload, result.payload_type, result.status, result.reason) == (text, expected_type, status, reason)
    assert result.risk_score is result.threshold is result.model_id is None
    assert not model.calls


def test_no_qr_and_multiple_qrs_abstain():
    model = ModelProbe()
    scan = ScannerService(model).scan
    left, right = qr("https://example.org"), qr("https://example.net")
    image = Image.new("RGB", (left.width + right.width + 20, max(left.height, right.height)), "white")
    assert scan(image_bytes(image)).status == "no_qr"
    image.paste(left)
    image.paste(right, (left.width + 20, 0))
    multiple = scan(image_bytes(image))
    assert (multiple.status, multiple.qr_count, multiple.payload) == ("multiple_qr", 2, None)
    assert not model.calls


def test_no_model_returns_no_score_and_test_model_obeys_same_result_contract():
    payload = "https://example.org/a?ref=fixture"
    content = image_bytes(qr(payload))
    result = ScannerService().scan(content)
    assert (result.status, result.payload, result.risk_score) == ("not_assessed", payload, None)
    model = ModelProbe()
    result = ScannerService(model).scan(content)
    assert (result.status, result.risk_score, result.threshold) == ("elevated_risk", 0.7, 0.7)
    assert result.response()["status_label"] == "Dự đoán: Liên kết độc hại"
    assert model.calls == [payload]
    below = ScannerService(ModelProbe(0.6999)).scan(content)
    assert below.status == "below_threshold"
    assert below.response()["status_label"] == "Dự đoán: Liên kết lành tính"


@pytest.mark.parametrize(("content", "status_code"), [
    (b"", 400),
    (b"not an image", 422),
    (b"0" * (MAX_IMAGE_BYTES + 1), 413),
], ids=["empty", "invalid", "oversized"])
def test_invalid_image_returns_expected_problem(content, status_code):
    with pytest.raises(ImageInputError) as error:
        ScannerService().scan(content)
    assert error.value.status_code == status_code
