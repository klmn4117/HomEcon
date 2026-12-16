"""Retry a small number of clipped product labels on the coded SEIYU layout."""

import unicodedata
from difflib import SequenceMatcher

import cv2
import numpy as np

from backend.ocr import PRICE_BOX, SEIYU_DEPARTMENT_PREFIX, ReceiptData


def agreed_name(original: str, color, contrast) -> str | None:
    candidate = unicodedata.normalize("NFKC", color["rec_text"]).strip()
    name = "".join(candidate.split())
    alternate = "".join(unicodedata.normalize("NFKC", contrast["rec_text"]).split())
    previous = "".join(original.split())
    if (
        name != alternate
        or name == previous
        or not len(previous) <= len(name) <= len(candidate) <= 500
        or "¥" in name
        or min(color["rec_score"], contrast["rec_score"]) < 0.85
    ):
        return None
    matcher = SequenceMatcher(None, previous, name)
    overlap = sum(block.size for block in matcher.get_matching_blocks())
    return candidate if overlap >= min(3, len(previous)) else None


def retry_seiyu_names(receipt: ReceiptData, texts, boxes, pixels, threads: int) -> bool:
    store = (receipt.store or "").casefold()
    if store not in {"seiyu", "西友"} or receipt.detail_items is not None:
        return False
    detections = [
        (unicodedata.normalize("NFKC", text).strip(), tuple(map(int, box)))
        for text, box in zip(texts, boxes, strict=True)
    ]
    prices = [(price, box) for text, box in detections if (price := PRICE_BOX.fullmatch(text))]
    candidates = []
    for text, (left, top, right, bottom) in detections:
        department = SEIYU_DEPARTMENT_PREFIX.match(text)
        if not department:
            continue
        name = text[department.end() :]
        height = bottom - top
        if height <= 0:
            continue
        # Prioritize boxes that are wider than the recognized glyphs can explain.
        # ASCII text uses less of the printed line than kana and kanji.
        glyphs = sum(0.55 if char.isascii() else 1 for char in name if not char.isspace())
        missing_width = (right - left) / height - 1.5 - 0.55 * glyphs
        if missing_width < 0.75:
            continue
        matches = [
            (price, price_box)
            for price, price_box in prices
            if right < price_box[0] and abs((top + bottom) - (price_box[1] + price_box[3])) < height
        ]
        if len(matches) != 1:
            continue
        price, price_box = matches[0]
        amount = int(price["digits"].replace(",", ""))
        items = [item for item in receipt.items if item.name == name and item.amount_jpy == amount]
        if len(items) != 1:
            continue
        crop = pixels[
            top + round(0.12 * height) : bottom - round(0.15 * height),
            left + round(1.5 * height) : price_box[0] - round(0.25 * height),
        ]
        if crop.size:
            candidates.append((missing_width, items[0], crop))
    if not candidates:
        return False

    from paddleocr import TextRecognition

    selected = sorted(candidates, key=lambda candidate: candidate[0], reverse=True)[:4]
    patches = []
    for _, _, crop in selected:
        gray = cv2.cvtColor(crop, cv2.COLOR_BGR2GRAY)
        contrast = cv2.createCLAHE(clipLimit=2.0, tileGridSize=(8, 2)).apply(gray)
        patches.extend((np.ascontiguousarray(crop), cv2.cvtColor(contrast, cv2.COLOR_GRAY2BGR)))
    model = TextRecognition(
        model_name="PP-OCRv5_server_rec", device="cpu", enable_mkldnn=False, cpu_threads=threads
    )
    recognized = iter(model.predict(patches, batch_size=2))
    changed = False
    for _, item, _ in selected:
        if name := agreed_name(item.name, next(recognized), next(recognized)):
            item.name = name
            changed = True
    return changed
