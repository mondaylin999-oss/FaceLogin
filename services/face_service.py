"""
Face detection and embedding -- the only module that talks to InsightFace.

Design notes
------------
* **One model, loaded once.**  :class:`FaceService` is a process-wide singleton
  created by :func:`get_face_service`.  ``FaceAnalysis.prepare()`` costs
  several seconds and a few hundred megabytes; doing it per request would make
  the app unusable.  A lock guards the lazy initialisation so two simultaneous
  first requests cannot both build the model.
* **InsightFace is imported lazily.**  Importing ``insightface`` pulls in
  onnxruntime and numpy extensions; the test-suite and ``flask db`` commands
  must not pay that cost, and CI machines without the model pack must still be
  able to import this module.
* **Everything the browser sends is untrusted.**  Frames are size-limited,
  decoded with OpenCV (never with ``eval``/``pickle``), and rejected with a
  specific, human-readable reason.
* **Embeddings are L2-normalised on the way out**, which makes cosine
  similarity a plain dot product and cosine distance ``1 - dot``.

Nothing here writes an embedding to a log.
"""

from __future__ import annotations

import base64
import binascii
import logging
import os
import re
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Sequence

import numpy as np

from services.exceptions import FaceRecognitionError

logger = logging.getLogger(__name__)

#: Matches the "data:image/jpeg;base64," prefix that a canvas toDataURL() adds.
_DATA_URL_RE = re.compile(r"^data:image/(?:jpeg|jpg|png|webp);base64,", re.IGNORECASE)

#: Hard ceiling on a single decoded frame, independent of MAX_CONTENT_LENGTH.
_MAX_FRAME_BYTES = 6 * 1024 * 1024


class FaceError(FaceRecognitionError):
    """Face-processing failure that is safe to show to the user.

    ``code`` is a short slug the JavaScript switches on; ``message`` is the
    sentence the user reads. Anything that is *not* safe to show raises a
    normal exception instead and is turned into a generic 500 by the error
    handlers.
    """

    def __init__(
        self, code: str, message: str, *, remediation_hint: str | None = None
    ) -> None:
        super().__init__(
            code, message, http_status=400, remediation_hint=remediation_hint
        )


@dataclass(frozen=True)
class FaceSample:
    """One detected face plus everything the rest of the app needs about it."""

    embedding: np.ndarray  # float32, L2-normalised, shape (512,)
    det_score: float
    bbox: tuple[float, float, float, float]
    #: Head rotation in degrees. Positive yaw = the subject turned towards
    #: their own LEFT (see :meth:`FaceService._measure_yaw`).
    yaw: float
    pitch: float
    #: Fraction of the frame's shorter side covered by the face box.
    size_ratio: float
    #: Variance of the Laplacian over the face crop -- a blur score.
    sharpness: float


class FaceService:
    """Detect faces and turn them into comparable vectors."""

    def __init__(self, config: Any) -> None:
        self.config = config
        self._analysis = None  # type: ignore[assignment]
        self._lock = threading.Lock()
        self.model_name: str = str(self._cfg("INSIGHTFACE_MODEL", "buffalo_l"))

    # ------------------------------------------------------------------ #
    # Configuration helpers                                              #
    # ------------------------------------------------------------------ #
    def _cfg(self, key: str, default: Any = None) -> Any:
        """Read a key from the Flask config mapping."""
        try:
            return self.config.get(key, default)
        except AttributeError:  # pragma: no cover - defensive
            return getattr(self.config, key, default)

    # ------------------------------------------------------------------ #
    # Model lifecycle                                                    #
    # ------------------------------------------------------------------ #
    @property
    def is_loaded(self) -> bool:
        """True once the InsightFace model is in memory."""
        return self._analysis is not None

    def load(self) -> None:
        """Build the InsightFace pipeline. Safe to call repeatedly."""
        if self._analysis is not None:
            return
        with self._lock:
            if self._analysis is not None:  # another thread won the race
                return

            model = self._cfg("INSIGHTFACE_MODEL", "buffalo_l")
            det_size = int(self._cfg("FACE_DET_SIZE", 640))
            providers = [
                p.strip()
                for p in str(
                    self._cfg("INSIGHTFACE_PROVIDERS", "CPUExecutionProvider")
                ).split(",")
                if p.strip()
            ] or ["CPUExecutionProvider"]

            home = self._cfg("INSIGHTFACE_HOME") or ""
            if home:
                # InsightFace reads this to decide where the model pack lives.
                os.environ["INSIGHTFACE_HOME"] = str(home)

            root = self._resolve_model_root()

            logger.info(
                "Loading InsightFace model %s (det_size=%d, providers=%s, root=%s)",
                model,
                det_size,
                ",".join(providers),
                root or "<default>",
            )
            try:
                # Imported here, not at module import time -- see module docstring.
                from insightface.app import FaceAnalysis  # type: ignore
            except Exception as exc:  # pragma: no cover - environment dependent
                raise RuntimeError(
                    "InsightFace is not installed. Run: pip install -r requirements-face.txt "
                    "(see requirements-face.txt for platform guidance). "
                    f"Password sign-in works without it. Import error: {type(exc).__name__}: {exc}"
                ) from exc

            try:
                kwargs = {"name": model, "providers": providers}
                if root:
                    # `root` makes InsightFace look in <root>/models/<name>/
                    # instead of ~/.insightface, so a model pack shipped with
                    # the project is used and nothing is downloaded.
                    kwargs["root"] = root
                analysis = FaceAnalysis(**kwargs)
                analysis.prepare(ctx_id=0, det_size=(det_size, det_size))
            except Exception as exc:  # pragma: no cover - environment dependent
                raise RuntimeError(
                    f"Could not prepare the InsightFace model {model!r}. "
                    f"Looked in {root or '~/.insightface'}/models/{model}/. "
                    "Either let it download (buffalo_l is 326 MB, buffalo_sc is 16 MB), "
                    "or fetch it once with:  python verify/download_model.py "
                    f"{model}"
                ) from exc

            self._analysis = analysis
            logger.info("InsightFace model %s ready.", model)

    def _resolve_model_root(self) -> str:
        """Where InsightFace should look for the model pack.

        Priority:
          1. ``INSIGHTFACE_ROOT`` from the environment, if set.
          2. The project-local ``insightface_model/`` folder, if it exists and
             actually contains a ``models/`` directory. Shipping the pack this
             way means no download on first run and no internet requirement.
          3. Empty string -- InsightFace uses its own default (~/.insightface)
             and downloads the pack if it is missing.
        """
        configured = str(self._cfg("INSIGHTFACE_ROOT") or "").strip()
        if configured:
            return configured

        base = self._cfg("BASE_DIR")
        if base is None:
            return ""
        local = Path(base) / "insightface_model"
        if (local / "models").is_dir():
            return str(local)
        return ""

    # ------------------------------------------------------------------ #
    # Frame decoding                                                     #
    # ------------------------------------------------------------------ #
    @staticmethod
    def decode_frame(payload: str | bytes) -> np.ndarray:
        """Turn a data URL / base64 string / raw JPEG bytes into a BGR image.

        Raises :class:`FaceError` with code ``bad_image`` for anything that is
        not a decodable picture.  This is the trust boundary between the
        browser and OpenCV.
        """
        import cv2  # local import keeps `import config` cheap

        if payload is None:
            raise FaceError("bad_image", "No image was received. Please try again.")

        if isinstance(payload, str):
            cleaned = _DATA_URL_RE.sub("", payload.strip())
            # A canvas data URL is ~4/3 the size of the JPEG it encodes.
            if len(cleaned) > _MAX_FRAME_BYTES * 4 // 3:
                raise FaceError(
                    "bad_image", "That image is too large. Please try again."
                )
            try:
                raw = base64.b64decode(cleaned, validate=False)
            except (binascii.Error, ValueError) as exc:
                raise FaceError(
                    "bad_image", "The camera image could not be read."
                ) from exc
        else:
            raw = bytes(payload)

        if not raw:
            raise FaceError(
                "bad_image", "The camera image was empty. Please try again."
            )
        if len(raw) > _MAX_FRAME_BYTES:
            raise FaceError("bad_image", "That image is too large. Please try again.")

        buffer = np.frombuffer(raw, dtype=np.uint8)
        image = cv2.imdecode(buffer, cv2.IMREAD_COLOR)
        if image is None or image.size == 0:
            raise FaceError("bad_image", "The camera image could not be decoded.")
        if image.ndim != 3 or image.shape[2] != 3:
            raise FaceError("bad_image", "The camera image is not a colour photo.")
        height, width = image.shape[:2]
        if width < 120 or height < 120:
            raise FaceError(
                "bad_image", "The camera resolution is too low for face recognition."
            )
        return image

    # ------------------------------------------------------------------ #
    # Detection + embedding                                              #
    # ------------------------------------------------------------------ #
    def detect(self, image: np.ndarray) -> list[Any]:
        """Run InsightFace over *image* and return its raw ``Face`` objects."""
        self.load()
        assert self._analysis is not None
        try:
            return list(self._analysis.get(image))
        except Exception as exc:  # pragma: no cover - runtime/model failure
            logger.exception("InsightFace inference failed")
            raise RuntimeError("Face analysis failed.") from exc

    def analyse(self, image: np.ndarray, *, enforce_quality: bool = True) -> FaceSample:
        """Detect exactly one good-quality face and return its :class:`FaceSample`.

        Raises :class:`FaceError` with one of these codes, each of which the
        frontend turns into a specific instruction:

        ``no_face``          nothing detected
        ``multiple_faces``   more than one person in frame
        ``low_confidence``   a detection too weak to trust
        ``too_far``          face too small
        ``too_close``        face too large / cropped
        ``blurry``           out-of-focus or motion-blurred frame
        """
        min_score = float(self._cfg("FACE_DET_SCORE_MIN", 0.60))
        faces = self.detect(image)

        # Ignore junk detections before counting how many people are present,
        # otherwise a poster on the wall becomes "multiple faces".
        faces = [
            f for f in faces if float(getattr(f, "det_score", 0.0)) >= min_score * 0.75
        ]

        if not faces:
            raise FaceError("no_face", "No face detected. Please look at the camera.")
        if len(faces) > 1:
            raise FaceError(
                "multiple_faces",
                "Multiple faces detected. Only one person should be visible.",
            )

        face = faces[0]
        det_score = float(getattr(face, "det_score", 0.0))
        if det_score < min_score:
            raise FaceError(
                "low_confidence",
                "The camera image is not clear enough. Improve the lighting and try again.",
            )

        bbox = tuple(
            float(v) for v in np.asarray(face.bbox, dtype=np.float32).ravel()[:4]
        )
        height, width = image.shape[:2]
        face_w = max(bbox[2] - bbox[0], 1.0)
        face_h = max(bbox[3] - bbox[1], 1.0)
        size_ratio = float(max(face_w, face_h) / max(min(width, height), 1))

        if enforce_quality:
            if size_ratio < float(self._cfg("FACE_MIN_RATIO", 0.18)):
                raise FaceError("too_far", "Please move closer to the camera.")
            if size_ratio > float(self._cfg("FACE_MAX_RATIO", 0.90)):
                raise FaceError(
                    "too_close", "Please move farther away from the camera."
                )

        sharpness = self._sharpness(image, bbox)
        blur_min = float(self._cfg("FACE_BLUR_MIN_VARIANCE", 45.0))
        if enforce_quality and blur_min > 0 and sharpness < blur_min:
            raise FaceError("blurry", "The image is blurry. Hold still and try again.")

        embedding = self._normalise(self._raw_embedding(face))
        yaw, pitch = self._measure_yaw(face)

        return FaceSample(
            embedding=embedding,
            det_score=det_score,
            bbox=bbox,  # type: ignore[arg-type]
            yaw=yaw,
            pitch=pitch,
            size_ratio=size_ratio,
            sharpness=sharpness,
        )

    def analyse_payload(
        self, payload: str | bytes, *, enforce_quality: bool = True
    ) -> FaceSample:
        """:meth:`decode_frame` followed by :meth:`analyse`."""
        return self.analyse(self.decode_frame(payload), enforce_quality=enforce_quality)

    # ------------------------------------------------------------------ #
    # Maths                                                              #
    # ------------------------------------------------------------------ #
    @staticmethod
    def _raw_embedding(face: Any) -> np.ndarray:
        """Pull the recognition vector out of an InsightFace ``Face``."""
        vector = getattr(face, "normed_embedding", None)
        if vector is None:
            vector = getattr(face, "embedding", None)
        if vector is None:
            raise RuntimeError(
                "The InsightFace model returned no recognition embedding. "
                "The model pack is probably detection-only; use buffalo_l."
            )
        return np.asarray(vector, dtype=np.float32).ravel()

    @staticmethod
    def _normalise(vector: np.ndarray) -> np.ndarray:
        """L2-normalise so that cosine similarity is a dot product."""
        array = np.asarray(vector, dtype=np.float32).ravel()
        norm = float(np.linalg.norm(array))
        if not np.isfinite(norm) or norm < 1e-8:
            raise FaceError(
                "bad_embedding", "The face could not be measured. Please try again."
            )
        return (array / norm).astype(np.float32)

    @staticmethod
    def cosine_distance(
        a: Sequence[float] | np.ndarray, b: Sequence[float] | np.ndarray
    ) -> float:
        """``1 - cosine_similarity``: 0.0 = identical direction, 2.0 = opposite."""
        va = np.asarray(a, dtype=np.float32).ravel()
        vb = np.asarray(b, dtype=np.float32).ravel()
        if va.size != vb.size or va.size == 0:
            raise ValueError("Cannot compare embeddings of different sizes.")
        na = float(np.linalg.norm(va))
        nb = float(np.linalg.norm(vb))
        if na < 1e-8 or nb < 1e-8:
            raise ValueError("Cannot compare a zero-length embedding.")
        return float(1.0 - float(np.dot(va, vb)) / (na * nb))

    @staticmethod
    def _sharpness(image: np.ndarray, bbox: tuple[float, float, float, float]) -> float:
        """Variance of the Laplacian over the face crop (higher = sharper)."""
        import cv2

        height, width = image.shape[:2]
        x1 = max(int(bbox[0]), 0)
        y1 = max(int(bbox[1]), 0)
        x2 = min(int(bbox[2]), width)
        y2 = min(int(bbox[3]), height)
        if x2 - x1 < 8 or y2 - y1 < 8:
            return 0.0
        crop = image[y1:y2, x1:x2]
        grey = cv2.cvtColor(crop, cv2.COLOR_BGR2GRAY)
        return float(cv2.Laplacian(grey, cv2.CV_64F).var())

    def _measure_yaw(self, face: Any) -> tuple[float, float]:
        """Return ``(yaw, pitch)`` in degrees.

        The *magnitude* comes from InsightFace's 3D pose estimate when the
        model pack provides one.  The *sign* is always derived from the five
        keypoints, because the sign convention of the pose array differs
        between model packs and a wrong sign would make "turn left" impossible
        to pass.

        Positive yaw = the subject turned towards their own left.
        Set ``LIVENESS_INVERT_YAW=true`` if your camera flips the image in
        hardware and the challenges feel mirrored.
        """
        ratio = self._keypoint_yaw_ratio(face)
        sign = 1.0 if ratio >= 0 else -1.0

        scale = float(self._cfg("LIVENESS_KPS_YAW_SCALE", 75.0))
        pose = getattr(face, "pose", None)
        pitch = 0.0
        if pose is not None:
            pose_array = np.asarray(pose, dtype=np.float32).ravel()
            if pose_array.size >= 3 and np.all(np.isfinite(pose_array)):
                pitch = float(pose_array[0])
                magnitude = float(abs(pose_array[1]))
            else:  # pragma: no cover - malformed pose
                magnitude = abs(ratio) * scale
        else:
            # buffalo_sc has no landmark model, so InsightFace sets no pose at
            # all. Map the keypoint ratio onto a degree-like scale so one
            # configuration value works with either pack. The mapping is
            # approximate -- see LIVENESS_KPS_YAW_SCALE in config.py.
            magnitude = abs(ratio) * scale

        yaw = sign * magnitude
        if bool(self._cfg("LIVENESS_INVERT_YAW", False)):
            yaw = -yaw
        return yaw, pitch

    @staticmethod
    def _keypoint_yaw_ratio(face: Any) -> float:
        """Horizontal nose offset relative to the eye line, in eye-widths.

        ``kps`` is InsightFace's five-point set:
        ``[left_eye, right_eye, nose, left_mouth, right_mouth]`` in image
        coordinates.  When the head turns, the nose projects towards the side
        the face points at, so this ratio is a reliable, model-independent
        direction cue.
        """
        kps = getattr(face, "kps", None)
        if kps is None:
            return 0.0
        points = np.asarray(kps, dtype=np.float32)
        if points.shape[0] < 3:
            return 0.0
        left_eye, right_eye, nose = points[0], points[1], points[2]
        eye_mid_x = (float(left_eye[0]) + float(right_eye[0])) / 2.0
        eye_span = abs(float(right_eye[0]) - float(left_eye[0]))
        if eye_span < 1e-3:
            return 0.0
        return float((float(nose[0]) - eye_mid_x) / eye_span)


# ---------------------------------------------------------------------- #
# Process-wide singleton                                                 #
# ---------------------------------------------------------------------- #
_service: FaceService | None = None
_service_lock = threading.Lock()


def _resolve_injected_service(config: Any | None) -> Any | None:
    """Return the app-injected face-recognition implementation, if any."""
    if config is None:
        return None

    from app_factory.dependencies import AppDependencies

    app_dependencies = None
    if isinstance(config, dict):
        app_dependencies = config.get("APP_DEPENDENCIES")
    elif hasattr(config, "get"):
        app_dependencies = config.get("APP_DEPENDENCIES")
    elif hasattr(config, "config"):
        app_dependencies = getattr(config, "config").get("APP_DEPENDENCIES")

    if app_dependencies is None:
        return None
    if isinstance(app_dependencies, AppDependencies):
        return app_dependencies.resolve_face_recognition()
    if hasattr(app_dependencies, "face_recognition"):
        return getattr(app_dependencies, "face_recognition")
    return None


def get_face_service(config: Any | None = None) -> FaceService:
    """Return the process-wide :class:`FaceService`.

    ``config`` is only used the first time; afterwards the existing instance is
    returned so the model is never loaded twice. If the app configuration has a
    custom face-recognition implementation injected, that instance is preferred.
    """
    global _service
    injected = _resolve_injected_service(config)
    if injected is not None:
        return injected
    if _service is None:
        with _service_lock:
            if _service is None:
                if config is None:
                    from flask import current_app

                    config = current_app.config
                _service = FaceService(config)
    return _service


def reset_face_service() -> None:
    """Drop the singleton. Used by the test-suite only."""
    global _service
    with _service_lock:
        _service = None
