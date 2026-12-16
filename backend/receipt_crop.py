"""Locate the receipt on a photo without resampling its printed text."""

import cv2
import numpy as np


def prepare_receipt(pixels: np.ndarray) -> tuple[np.ndarray, bool]:
    cropped = crop_receipt(pixels)
    if pixels.shape[0] >= pixels.shape[1] or cropped.shape != pixels.shape:
        return cropped, False

    # A landscape photo can contain a sideways receipt even when its EXIF
    # orientation is normal. Confirm its outline in portrait before rotating.
    portrait = cv2.rotate(pixels, cv2.ROTATE_90_CLOCKWISE)
    oriented = crop_receipt(portrait)
    if oriented.shape == portrait.shape:
        return cropped, False
    return oriented, True


def crop_receipt(pixels: np.ndarray) -> np.ndarray:
    height, width = pixels.shape[:2]
    scale = min(1.0, 900 / max(height, width))
    if min(height, width) * scale < 90:
        return pixels
    preview = cv2.resize(pixels, None, fx=scale, fy=scale, interpolation=cv2.INTER_AREA)
    preview_height, preview_width = preview.shape[:2]
    preview_area = preview_height * preview_width

    kernel = cv2.getStructuringElement(cv2.MORPH_RECT, (9, 9))
    yellow = cv2.cvtColor(preview, cv2.COLOR_RGB2LAB)[:, :, 2]
    gray = cv2.cvtColor(preview, cv2.COLOR_RGB2GRAY)
    _, paper_mask = cv2.threshold(
        cv2.GaussianBlur(yellow, (5, 5), 0), 0, 255, cv2.THRESH_BINARY_INV | cv2.THRESH_OTSU
    )
    edges = cv2.Canny(cv2.GaussianBlur(gray, (5, 5), 0), 35, 100)

    # Prefer a full outline, even if a color region has a larger area.
    candidates = []
    for from_color, mask in ((True, paper_mask), (False, edges)):
        closed = cv2.morphologyEx(mask, cv2.MORPH_CLOSE, kernel, iterations=2)
        contours, _ = cv2.findContours(closed, cv2.RETR_LIST, cv2.CHAIN_APPROX_SIMPLE)
        for contour in contours:
            area = cv2.contourArea(contour)
            if not 0.12 * preview_area <= area <= 0.82 * preview_area:
                continue
            x, y, w, h = cv2.boundingRect(contour)
            if h < 1.25 * w or w < 70:
                continue
            hull = cv2.convexHull(contour)
            perimeter = cv2.arcLength(hull, True)
            quadrilateral = any(
                len(cv2.approxPolyDP(hull, ratio * perimeter, True)) == 4
                for ratio in (0.012, 0.018)
            )
            inset = min(x, y, preview_width - x - w, preview_height - y - h)
            if quadrilateral and inset >= 5 and area >= 0.75 * cv2.contourArea(hull):
                candidates.append((True, area, x, y, w, h))
            elif from_color and inset >= 5 and area >= 0.72 * w * h:
                # A solid color region can guide a loose crop when an edge is irregular.
                candidates.append((False, area, x, y, w, h))

    if not candidates:
        return pixels
    full_outline, _, x, y, w, h = max(candidates)
    margin = 0.025 if full_outline else 0.10
    pad_x = round(preview_width * margin)
    pad_y = round(preview_height * margin)
    left = max(0, int((x - pad_x) * width / preview_width))
    top = max(0, int((y - pad_y) * height / preview_height))
    right = min(width, round((x + w + pad_x) * width / preview_width))
    bottom = min(height, round((y + h + pad_y) * height / preview_height))
    return pixels[top:bottom, left:right]
