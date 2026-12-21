"""Locate the receipt on a photo without resampling its printed text."""

from dataclasses import dataclass, replace

import cv2
import numpy as np


@dataclass(frozen=True)
class PreparedReceipt:
    pixels: np.ndarray
    rotated: bool = False
    clipped_top: bool = False
    clipped_bottom: bool = False


def prepare_receipt(pixels: np.ndarray) -> PreparedReceipt:
    candidate = locate_receipt(pixels)
    if pixels.shape[0] >= pixels.shape[1] or candidate.pixels is not pixels:
        return candidate

    # A landscape photo can contain a sideways receipt even when its EXIF
    # orientation is normal. Confirm an outline in portrait before rotating.
    portrait = cv2.rotate(pixels, cv2.ROTATE_90_CLOCKWISE)
    oriented = locate_receipt(portrait)
    return replace(oriented, rotated=True) if oriented.pixels is not portrait else candidate


def crop_receipt(pixels: np.ndarray) -> np.ndarray:
    return locate_receipt(pixels).pixels


def locate_receipt(pixels: np.ndarray) -> PreparedReceipt:
    height, width = pixels.shape[:2]
    scale = min(1.0, 900 / max(height, width))
    if min(height, width) * scale < 90:
        return PreparedReceipt(pixels)
    preview = cv2.resize(pixels, None, fx=scale, fy=scale, interpolation=cv2.INTER_AREA)
    preview_height, preview_width = preview.shape[:2]
    preview_area = preview_height * preview_width

    kernel = cv2.getStructuringElement(cv2.MORPH_RECT, (9, 9))
    lab = cv2.cvtColor(preview, cv2.COLOR_RGB2LAB)
    yellow = lab[:, :, 2]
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

    outline = max(candidates) if candidates else None
    partial = clipped_paper_box(gray, lab, paper_mask, kernel)
    if partial is not None and (
        outline is None or not outline[0] or same_paper(outline[2:], partial[0])
    ):
        box, top, bottom = partial
        return PreparedReceipt(
            slice_with_margin(pixels, preview.shape, box, 0.07),
            clipped_top=top,
            clipped_bottom=bottom,
        )
    if outline is not None:
        margin = 0.025 if outline[0] else 0.10
        return PreparedReceipt(slice_with_margin(pixels, preview.shape, outline[2:], margin))
    sides = supported_side_bounds(gray)
    if sides is not None:
        left, right = sides
        # The top and bottom are not inferred. Keep every row of the input.
        box = (left, 0, right - left, preview_height)
        return PreparedReceipt(slice_with_margin(pixels, preview.shape, box, 0.09))
    return PreparedReceipt(pixels)


def same_paper(full_box, partial_box) -> bool:
    # A shadow boundary can close an apparently complete, shorter outline.
    # Prefer the extending contour only if it covers the same paper strip.
    x, y, w, h = full_box
    px, py, pw, ph = partial_box
    overlap_w = max(0, min(x + w, px + pw) - max(x, px))
    overlap_h = max(0, min(y + h, py + ph) - max(y, py))
    return overlap_w >= 0.72 * max(w, pw) and overlap_w * overlap_h >= 0.82 * w * h


def clipped_paper_box(
    gray: np.ndarray, lab: np.ndarray, color_mask: np.ndarray, kernel: np.ndarray
):
    """Accept a partial outline only with two distinct sides and broad edge contact."""
    a = lab[:, :, 1].astype(np.int16)
    b = lab[:, :, 2].astype(np.int16)
    light_paper = ((gray >= 145) & (abs(a - 128) <= 16) & (abs(b - 128) <= 22)).astype(np.uint8)
    bright = find_clipped_region(light_paper, light_paper, kernel)
    if bright is not None:
        return bright
    # Lab color separation can still trace the two sides when a shadow makes
    # part of the paper too dark, but require visible light paper as evidence.
    return find_clipped_region((color_mask > 0).astype(np.uint8), light_paper, kernel)


def find_clipped_region(mask: np.ndarray, light_paper: np.ndarray, kernel: np.ndarray):
    height, width = mask.shape
    filled = cv2.morphologyEx(mask, cv2.MORPH_CLOSE, kernel, iterations=2)
    contours, _ = cv2.findContours(filled, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    candidates = []
    for contour in contours:
        area = cv2.contourArea(contour)
        if not 0.14 * height * width <= area <= 0.82 * height * width:
            continue
        x, y, w, h = cv2.boundingRect(contour)
        if x < 10 or width - x - w < 10 or w < 70 or h < 1.25 * w:
            continue
        if area < 0.70 * w * h or light_paper[y : y + h, x : x + w].mean() < 0.25:
            continue
        # Use real pixels, not the closed mask, at the actual photo boundaries.
        middle = slice(x + w // 5, x + w - w // 5)
        top = y == 0 and mask[:3, middle].mean() >= 0.70
        bottom = y + h == height and mask[-3:, middle].mean() >= 0.70
        if not (top or bottom):
            continue
        middle_rows = slice(y + h // 4, y + 3 * h // 4)
        # Both surrounding strips must be unlike the paper: don't crop a white
        # page or a patch guessed from noise in a nearly uniform background.
        left = mask[middle_rows, x - 8 : x - 2].mean()
        right = mask[middle_rows, x + w + 2 : x + w + 8].mean()
        if max(left, right) > 0.35:
            continue
        candidates.append((area, (x, y, w, h), bool(top), bool(bottom)))
    if not candidates:
        return None
    _, box, top, bottom = max(candidates)
    return box, top, bottom


@dataclass(frozen=True)
class PaperSide:
    x1: int
    y1: int
    x2: int
    y2: int

    @property
    def height(self) -> int:
        return self.y2 - self.y1

    def x_at(self, y):
        return self.x1 + (y - self.y1) * (self.x2 - self.x1) / self.height


def side_contrast(gray: np.ndarray, rows: np.ndarray, side: PaperSide, sign: int) -> float:
    x = np.rint(side.x_at(rows)).astype(int)
    if (x < 18).any() or (x >= gray.shape[1] - 18).any():
        return 0.0
    offsets = np.arange(6, 17)
    inside = np.median(gray[rows[:, None], x[:, None] + sign * offsets], axis=1)
    outside = np.median(gray[rows[:, None], x[:, None] - sign * offsets], axis=1)
    return float(np.mean((inside >= 115) & (inside >= outside + 14)))


def supported_side_bounds(gray: np.ndarray) -> tuple[int, int] | None:
    """Crop background only when two long, bright-inward edges agree."""
    height, width = gray.shape
    if height < width:
        return None
    edges = cv2.Canny(cv2.GaussianBlur(gray, (5, 5), 0), 25, 75)
    lines = cv2.HoughLinesP(
        edges, 1, np.pi / 180, 40, minLineLength=round(height * 0.18), maxLineGap=20
    )
    if lines is None:
        return None
    sides = []
    for line in lines[:, 0, :]:
        x1, y1, x2, y2 = map(int, line)
        if y1 > y2:
            x1, y1, x2, y2 = x2, y2, x1, y1
        if y2 - y1 >= height * 0.18 and abs(x2 - x1) <= (y2 - y1) * 0.28:
            sides.append(PaperSide(x1, y1, x2, y2))
    sides = sorted(sides, key=lambda side: side.height, reverse=True)[:36]
    best = None
    for left in sides:
        for right in sides:
            gaps = [right.x_at(y) - left.x_at(y) for y in (0, height / 2, height - 1)]
            if min(gaps) < 0.18 * width or max(gaps) > 0.65 * width:
                continue
            start, end = max(left.y1, right.y1), min(left.y2, right.y2)
            if end - start < 0.25 * height:
                continue
            rows = np.arange(start, end, 5)
            evidence = side_contrast(gray, rows, left, 1), side_contrast(gray, rows, right, -1)
            if min(evidence) < 0.33 or max(evidence) < 0.75:
                continue
            x1 = max(0, round(min(left.x_at(0), left.x_at(height - 1))))
            x2 = min(width, round(max(right.x_at(0), right.x_at(height - 1))))
            if x2 - x1 >= 0.76 * width:
                continue
            score = min(evidence) + max(evidence) + (end - start) / height
            candidate = score, x1, x2
            if best is None or candidate > best:
                best = candidate
    return None if best is None else best[1:]


def slice_with_margin(pixels: np.ndarray, preview_shape, box, margin: float) -> np.ndarray:
    height, width = pixels.shape[:2]
    preview_height, preview_width = preview_shape[:2]
    x, y, w, h = box
    pad_x = round(preview_width * margin)
    pad_y = round(preview_height * margin)
    left = max(0, int((x - pad_x) * width / preview_width))
    top = max(0, int((y - pad_y) * height / preview_height))
    right = min(width, round((x + w + pad_x) * width / preview_width))
    bottom = min(height, round((y + h + pad_y) * height / preview_height))
    return pixels[top:bottom, left:right]
