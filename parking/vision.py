"""Optional AI adapters. Heavy model libraries load only when a feature is invoked.

Set LICENSE_PLATE_MODEL to trained YOLOv8 weights before using plate detection.
This module does not open a camera or change parking records; callers must present
the recognized result to an operator for review before passing it to services.py.
"""
import os
from functools import lru_cache


class VisionUnavailable(RuntimeError):
    pass


@lru_cache(maxsize=1)
def _plate_model():
    weights = os.environ.get("LICENSE_PLATE_MODEL", "").strip()
    if not weights or not os.path.isfile(weights):
        raise VisionUnavailable("Set LICENSE_PLATE_MODEL to the trained plate-detection .pt weights file.")
    try:
        from ultralytics import YOLO
    except ImportError as exc:
        raise VisionUnavailable("Install the optional Ultralytics package to enable plate detection.") from exc
    return YOLO(weights)


@lru_cache(maxsize=1)
def _ocr_reader():
    try:
        import easyocr
    except ImportError as exc:
        raise VisionUnavailable("Install the optional EasyOCR package to enable plate text recognition.") from exc
    return easyocr.Reader(["en"], gpu=False)


def recognize_plate(image):
    """Return normalized candidates with confidence and crop; does not save or mutate data."""
    try:
        import cv2
    except ImportError as exc:
        raise VisionUnavailable("Install OpenCV to enable image processing.") from exc

    model = _plate_model()
    height, width = image.shape[:2]
    results = model.predict(source=image, verbose=False)
    candidates = []
    for result in results:
        for box in result.boxes:
            score = float(box.conf[0])
            x1, y1, x2, y2 = (int(value) for value in box.xyxy[0].tolist())
            pad_x, pad_y = max(4, (x2 - x1) // 12), max(4, (y2 - y1) // 8)
            crop = image[max(0, y1 - pad_y):min(height, y2 + pad_y), max(0, x1 - pad_x):min(width, x2 + pad_x)]
            if crop.size == 0:
                continue
            text_items = _ocr_reader().readtext(crop, detail=1, paragraph=False)
            raw = "".join(item[1] for item in text_items)
            from .services import normalize_plate, is_supported_plate
            plate = normalize_plate(raw)
            candidates.append({"plate": plate, "valid": is_supported_plate(plate), "confidence": score,
                               "box": (x1, y1, x2, y2), "crop": crop})
    return sorted(candidates, key=lambda item: item["confidence"], reverse=True)


def cosine_similarity(left, right):
    """Compare two face embeddings; threshold selection requires local calibration."""
    import numpy as np

    a, b = np.asarray(left, dtype=float), np.asarray(right, dtype=float)
    if a.ndim != 1 or a.shape != b.shape or not a.size:
        raise ValueError("Face embeddings must be non-empty vectors with matching dimensions.")
    denominator = float(np.linalg.norm(a) * np.linalg.norm(b))
    if denominator == 0:
        raise ValueError("Face embeddings cannot have zero magnitude.")
    return float(np.dot(a, b) / denominator)
