"""Locate the ink of individual glyphs inside OCR price regions."""

import unicodedata
from math import ceil, dist

import cv2
import numpy as np

from backend.ocr import PriceGlyphs


def locate_price_glyphs(pixels, texts, polygons):
    gray = cv2.cvtColor(pixels, cv2.COLOR_BGR2GRAY)
    return [
        price_glyphs(gray, text, polygon) for text, polygon in zip(texts, polygons, strict=True)
    ]


def price_glyphs(gray, text, polygon):
    text = "".join(unicodedata.normalize("NFKC", text).split())
    if not text.startswith("¥") or len(text) < 2:
        return None
    corners = np.asarray(polygon, dtype=np.float32)
    if corners.shape != (4, 2):
        return None
    upper_left, upper_right, lower_right, lower_left = corners
    width = ceil(max(dist(upper_left, upper_right), dist(lower_left, lower_right)))
    height = ceil(max(dist(upper_left, lower_left), dist(upper_right, lower_right)))
    if width <= len(text) or height < 8:
        return None
    rectangle = np.float32([[0, 0], [width, 0], [width, height], [0, height]])
    transform = cv2.getPerspectiveTransform(corners, rectangle)
    patch = cv2.warpPerspective(gray, transform, (width, height), borderValue=255)
    _, ink = cv2.threshold(patch, 0, 255, cv2.THRESH_BINARY_INV | cv2.THRESH_OTSU)
    left_right = glyph_spans(ink, height)
    y = float(corners[:, 1].mean())
    if len(left_right) > len(text):
        # A faint digit can break into strokes. Join only gaps under a small
        # fraction of its height, then require a one-to-one match with OCR.
        left_right = merge_spans(left_right, gap=max(1, round(height / 25)))
    if len(left_right) != len(text):
        return PriceGlyphs(y, ())
    midline = np.float32([[(x, height / 2) for span in left_right for x in span]])
    mapped = cv2.perspectiveTransform(midline, cv2.getPerspectiveTransform(rectangle, corners))[0]
    edges = tuple(
        (float(left[0]), float(right[0]))
        for left, right in zip(mapped[::2], mapped[1::2], strict=True)
    )
    return PriceGlyphs(y, edges)


def glyph_spans(ink, height):
    _, _, components, _ = cv2.connectedComponentsWithStats(ink, connectivity=8)
    intervals = sorted(
        (int(x), int(x + width))
        for x, _, width, _, area in components[1:]
        if area >= max(3, height / 7)
    )
    return merge_spans(intervals, gap=-1)


def merge_spans(intervals, gap):
    spans = []
    for left, right in intervals:
        if spans and left - spans[-1][1] <= gap:
            spans[-1] = (spans[-1][0], max(spans[-1][1], right))
        else:
            spans.append((left, right))
    return spans
