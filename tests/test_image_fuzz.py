"""Bounded synthetic image fuzzing of the decoder and HTTP trust boundaries."""

import base64
import json

import cv2
from hypothesis import given, settings, strategies as st
import numpy as np
import pytest

from models.face_data import FaceData
from models.login_log import LoginLog
from models.session_record import SessionRecord
from services.face_service import FaceError, FaceService, _MAX_FRAME_BYTES

FUZZ = settings(max_examples=60, derandomize=True, database=None, deadline=None)
HTTP = settings(FUZZ, max_examples=24)
PATHS = ["/api/face/login", "/api/face/register"]
NONIMAGES = [
    b"<svg onload='alert(1)'></svg>",
    b"PK\x03\x04not-a-picture",
    b"\x80\x04pickle-is-not-an-image",
]


def encoded_image(channels=3, dtype=np.uint8, height=128, width=128, extension=".png"):
    shape = (height, width) if channels == 1 else (height, width, channels)
    # Synthetic checkerboard, never a real biometric sample.
    pixels = np.indices((height, width)).sum(axis=0) % 2 * 255
    if channels != 1:
        pixels = np.repeat(pixels[:, :, None], channels, axis=2)
    ok, encoded = cv2.imencode(extension, pixels.astype(dtype).reshape(shape))
    assert ok
    return encoded.tobytes()


def data_url(raw, mime="png"):
    return f"data:image/{mime};base64," + base64.b64encode(raw).decode("ascii")


def assert_picture(image):
    assert image.dtype == np.uint8
    assert image.ndim == 3 and image.shape[2] == 3
    assert min(image.shape[:2]) >= 120


def decode_or_safe_rejection(payload):
    try:
        image = FaceService.decode_frame(payload)
    except FaceError as error:
        assert error.code == "bad_image"
    else:
        # Truncated JPEGs and mutated files can still be legitimate pictures.
        # Acceptance is not itself an authentication or enrollment success.
        assert_picture(image)


@FUZZ
@given(raw=st.binary(max_size=4096))
def test_generated_bytes_have_a_picture_or_safe_error(raw):
    # An invalid signature prevents random bytes from declaring huge dimensions.
    decode_or_safe_rejection(b"FUZZ-NOT-AN-IMAGE\x00" + raw)


@FUZZ
@given(payload=st.text(max_size=4096))
def test_generated_unicode_image_strings_fail_safely(payload):
    decode_or_safe_rejection(payload)


@pytest.mark.parametrize(
    "channels,dtype",
    [(1, np.uint8), (3, np.uint8), (4, np.uint8), (1, np.uint16), (4, np.uint16)],
)
def test_unusual_png_channels_and_bit_depth_normalize(channels, dtype):
    raw = encoded_image(channels, dtype)
    image = FaceService.decode_frame(data_url(raw))
    assert_picture(image)
    assert image.shape == (128, 128, 3)


@pytest.mark.parametrize("height,width", [(119, 128), (128, 119), (1, 128), (120, 120)])
def test_resolution_boundary_uses_decoded_dimensions(height, width):
    raw = encoded_image(height=height, width=width)
    if min(height, width) < 120:
        with pytest.raises(FaceError, match="resolution"):
            FaceService.decode_frame(raw)
    else:
        assert_picture(FaceService.decode_frame(raw))


@pytest.mark.parametrize(
    "extension,mime", [(".png", "png"), (".jpg", "jpeg"), (".webp", "webp")]
)
def test_truncation_corpus_has_no_unhandled_decoder_errors(extension, mime):
    raw = encoded_image(extension=extension)
    for offset in [0, 1, 8, 16, len(raw) // 2, len(raw) - 1]:
        decode_or_safe_rejection(data_url(raw[:offset], mime))


def test_generated_png_body_mutations_remain_bounded():
    raw = encoded_image()

    @FUZZ
    @given(
        offset=st.integers(min_value=33, max_value=len(raw) - 1),
        mask=st.integers(min_value=1, max_value=255),
    )
    def check(offset, mask):
        # Keep the signature/IHDR (including dimensions) untouched.
        mutated = bytearray(raw)
        mutated[offset] ^= mask
        decode_or_safe_rejection(data_url(mutated))

    check()


@pytest.mark.parametrize("as_text", [False, True])
def test_byte_ceiling_is_enforced_before_native_decode(monkeypatch, as_text):
    calls = []

    def native_decode(buffer, flags):
        calls.append(buffer.size)
        return np.zeros((120, 120, 3), dtype=np.uint8)

    monkeypatch.setattr(cv2, "imdecode", native_decode)
    at_limit = b"x" * _MAX_FRAME_BYTES
    too_big = at_limit + b"x"
    transform = data_url if as_text else lambda value: value
    assert_picture(FaceService.decode_frame(transform(at_limit)))
    assert calls == [_MAX_FRAME_BYTES]
    with pytest.raises(FaceError, match="too large"):
        FaceService.decode_frame(transform(too_big))
    assert calls == [_MAX_FRAME_BYTES]


@pytest.mark.parametrize(
    "prefix", ["data:image/png;base64,", "DATA:IMAGE/PNG;BASE64,", ""]
)
def test_supported_wrappers_decode_same_pixels(prefix):
    raw = encoded_image()
    payload = " \n" + prefix + base64.b64encode(raw).decode("ascii") + "\t "
    assert np.array_equal(
        FaceService.decode_frame(payload), FaceService.decode_frame(raw)
    )


@pytest.mark.parametrize("raw", NONIMAGES)
def test_nonimage_active_content_is_never_interpreted(raw):
    with pytest.raises(FaceError) as error:
        FaceService.decode_frame(data_url(raw))
    assert error.value.code == "bad_image"


def test_image_with_trailing_active_content_is_only_decoded_as_pixels():
    raw = encoded_image()
    suffix = b"<script>throw new Error('synthetic-fuzz')</script>"
    # Acceptance proves pixel decoding, not strict container validation.
    assert np.array_equal(
        FaceService.decode_frame(raw + suffix), FaceService.decode_frame(raw)
    )


@pytest.fixture(params=PATHS)
def image_endpoint(request, app, client, detector, logged_in):
    path = request.param
    if path.endswith("register"):
        logged_in("image-fuzz")
        with app.app_context():
            assert (
                client.post(
                    "/api/face/register/start", json={"biometric_consent": True}
                ).status_code
                == 200
            )
    detector.set_default([])
    return path, app, client, detector


def assert_rejected_without_side_effects(endpoint, response, code="bad_image"):
    path, app, client, detector = endpoint
    assert response.status_code == 400
    body = response.get_json()
    assert body["code"] == code
    assert not body["success"]
    assert b"Traceback" not in response.data
    assert FaceData.query.count() == 0
    assert LoginLog.query.filter_by(success=True, login_method="face").count() == 0
    assert SessionRecord.query.count() == (1 if path.endswith("register") else 0)
    with client.session_transaction() as cookie:
        assert ("_user_id" in cookie) is path.endswith("register")


def test_generated_invalid_payloads_reach_both_endpoints(image_endpoint):
    path, app, client, detector = image_endpoint
    baseline_sessions = SessionRecord.query.count()

    @HTTP
    @given(raw=st.binary(max_size=4096), field=st.sampled_from(["image", "frame"]))
    def check(raw, field):
        payload = data_url(b"FUZZ-NOT-AN-IMAGE\x00" + raw)
        with app.app_context():
            response = client.post(path, json={field: payload})
            assert_rejected_without_side_effects(image_endpoint, response)
            assert detector.calls == 0
            assert SessionRecord.query.count() == baseline_sessions

    check()


def test_wrong_type_image_fields_are_client_errors(image_endpoint):
    path, app, client, detector = image_endpoint

    @HTTP
    @given(
        payload=st.one_of(
            st.none(),
            st.booleans(),
            st.integers(),
            st.lists(st.integers(), max_size=4),
            st.dictionaries(st.text(max_size=8), st.integers(), max_size=3),
        )
    )
    def check(payload):
        with app.app_context():
            response = client.post(path, json={"image": payload})
            assert_rejected_without_side_effects(image_endpoint, response)
            assert detector.calls == 0

    check()


def test_nonobject_and_malformed_json_fail_before_decode(image_endpoint):
    path, app, client, detector = image_endpoint
    for raw in ["true", "123", "[]", '"image"', "null", '{"image":', "not-json"]:
        with app.app_context():
            response = client.post(path, data=raw, content_type="application/json")
            assert_rejected_without_side_effects(image_endpoint, response)
            assert detector.calls == 0


def test_truncated_headers_rejected_before_detection(image_endpoint):
    path, app, client, detector = image_endpoint
    for raw in NONIMAGES:
        with app.app_context():
            response = client.post(path, json={"image": data_url(raw)})
            assert_rejected_without_side_effects(image_endpoint, response)
            assert detector.calls == 0
    for extension in [".png", ".jpg", ".webp"]:
        raw = encoded_image(extension=extension)
        for offset in [1, 8, 16]:
            with app.app_context():
                response = client.post(path, json={"image": data_url(raw[:offset])})
                assert_rejected_without_side_effects(image_endpoint, response)
                assert detector.calls == 0


def test_valid_unusual_channel_images_reach_detector(image_endpoint):
    path, app, client, detector = image_endpoint
    for channels, dtype in [
        (1, np.uint8),
        (3, np.uint8),
        (4, np.uint8),
        (1, np.uint16),
        (4, np.uint16),
    ]:
        with app.app_context():
            response = client.post(
                path, json={"image": data_url(encoded_image(channels, dtype))}
            )
            assert_rejected_without_side_effects(image_endpoint, response, "no_face")
    assert detector.calls == 5


def test_oversized_http_body_is_413_without_detection(image_endpoint):
    path, app, client, detector = image_endpoint
    app.config["MAX_CONTENT_LENGTH"] = 1024
    with app.app_context():
        response = client.post(
            path,
            data=json.dumps({"image": "x" * 2048}),
            content_type="application/json",
        )
        assert response.status_code == 413
        assert response.get_json()["code"] == "too_large"
        assert detector.calls == 0
        assert FaceData.query.count() == 0


def test_oversized_encoded_image_is_400_without_detection(image_endpoint):
    path, app, client, detector = image_endpoint
    # Raise only the test HTTP cap so the independent decoder cap is exercised.
    app.config["MAX_CONTENT_LENGTH"] = 10 * 1024 * 1024
    with app.app_context():
        response = client.post(
            path, json={"image": "A" * (_MAX_FRAME_BYTES * 4 // 3 + 4)}
        )
        assert_rejected_without_side_effects(image_endpoint, response)
        assert detector.calls == 0
