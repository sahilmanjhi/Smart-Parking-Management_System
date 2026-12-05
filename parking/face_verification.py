"""Local face embedding and comparison for the prototype exit workflow."""
import base64
import binascii
from functools import lru_cache
from io import BytesIO
import os

from PIL import Image, UnidentifiedImageError

from .vision import cosine_similarity

MAX_CAPTURE_BYTES = 1536 * 1024
MAX_CAPTURE_PIXELS = 2_000_000


class FaceCaptureError(ValueError):
    """The submitted camera capture cannot be used for face verification."""


class FaceVerificationUnavailable(RuntimeError):
    """The local recognition model or its required configuration is unavailable."""


def _decode_capture(data_url):
    prefix = "data:image/jpeg;base64,"
    if not isinstance(data_url, str) or not data_url.startswith(prefix):
        raise FaceCaptureError("Capture a JPEG image using the camera.")
    encoded = data_url[len(prefix):]
    if len(encoded) > (MAX_CAPTURE_BYTES * 4 // 3) + 8:
        raise FaceCaptureError("The camera image is too large. Capture it again.")
    try:
        image_bytes = base64.b64decode(encoded, validate=True)
    except (binascii.Error, ValueError) as exc:
        raise FaceCaptureError("The camera image could not be read. Capture it again.") from exc
    if not image_bytes or len(image_bytes) > MAX_CAPTURE_BYTES:
        raise FaceCaptureError("The camera image is too large or empty. Capture it again.")

    try:
        with Image.open(BytesIO(image_bytes)) as image:
            if image.format != "JPEG" or image.width * image.height > MAX_CAPTURE_PIXELS:
                raise FaceCaptureError("Use a smaller JPEG camera capture.")
            image.verify()
    except (UnidentifiedImageError, OSError, Image.DecompressionBombError) as exc:
        raise FaceCaptureError("The camera image is invalid. Capture it again.") from exc
    return image_bytes


@lru_cache(maxsize=1)
def _face_model():
    try:
        from insightface.app import FaceAnalysis
    except ImportError as exc:
        raise FaceVerificationUnavailable(
            "Face recognition is not installed. Install the project requirements and restart the server."
        ) from exc

    model_name = os.environ.get("INSIGHTFACE_MODEL", "buffalo_l")
    try:
        model = FaceAnalysis(name=model_name, providers=["CPUExecutionProvider"])
        model.prepare(ctx_id=-1, det_size=(640, 640))
    except (OSError, RuntimeError, ValueError) as exc:
        raise FaceVerificationUnavailable(
            f"Could not load the InsightFace '{model_name}' model. Check its local model files and dependencies."
        ) from exc
    return model


def extract_face_embedding(data_url):
    image_bytes = _decode_capture(data_url)
    try:
        import cv2
        import numpy as np
    except ImportError as exc:
        raise FaceVerificationUnavailable(
            "OpenCV and NumPy are required for face verification. Install the project requirements."
        ) from exc

    image = cv2.imdecode(np.frombuffer(image_bytes, dtype=np.uint8), cv2.IMREAD_COLOR)
    if image is None:
        raise FaceCaptureError("The camera image could not be decoded. Capture it again.")

    faces = _face_model().get(image)
    if not faces:
        raise FaceCaptureError("No face was detected. Center the driver's face and capture again.")
    if len(faces) != 1:
        raise FaceCaptureError("Capture again with only one face visible.")
    return faces[0].normed_embedding.astype(float).tolist()


def face_matches(reference, candidate):
    configured_threshold = os.environ.get("FACE_MATCH_THRESHOLD")
    if configured_threshold is None:
        raise FaceVerificationUnavailable(
            "Set FACE_MATCH_THRESHOLD to a locally calibrated value before enabling face verification."
        )
    try:
        threshold = float(configured_threshold)
    except ValueError as exc:
        raise FaceVerificationUnavailable("FACE_MATCH_THRESHOLD must be a number from 0 to 1.") from exc
    if not 0 <= threshold <= 1:
        raise FaceVerificationUnavailable("FACE_MATCH_THRESHOLD must be a number from 0 to 1.")

    try:
        similarity = cosine_similarity(reference, candidate)
    except (TypeError, ValueError) as exc:
        raise FaceVerificationUnavailable(
            "The enrolled face template is invalid. Re-enroll the driver before verifying exit."
        ) from exc
    return similarity >= threshold, similarity
