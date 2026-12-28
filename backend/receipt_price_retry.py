"""Optional independent reading with ink beyond a corroborated price guide removed."""

import unicodedata
from dataclasses import dataclass

from backend.ocr import (
    FLAGGED_ITEM_LINE,
    PRICE_BOX,
    SEIYU_DEPARTMENT_PREFIX,
    PriceAnchors,
    ReceiptData,
    has_seiyu_department_column,
)


@dataclass(frozen=True)
class ReceiptRead:
    receipt: ReceiptData
    texts: list
    boxes: list
    anchors: PriceAnchors | None
    item_positions: tuple[tuple[float, float], ...] = ()


def matches_printed_subtotal(read: ReceiptRead, anchors: PriceAnchors) -> bool:
    items = read.receipt.items
    return bool(
        anchors.subtotal is not None and anchors.count == len(items)
        and sum(item.amount_jpy for item in items) == anchors.subtotal[0]
    )


def should_retry(read: ReceiptRead) -> bool:
    anchors = read.anchors
    return bool(
        anchors is not None and anchors.reliable and read.receipt.total_jpy == anchors.total
        and read.receipt.detail_items is None
        and not matches_printed_subtotal(read, anchors)
    )


def cut_right_of_price_guide(pixels, anchors: PriceAnchors):
    import numpy as np

    if not anchors.reliable or anchors.column is None:
        return None
    height, width = pixels.shape[:2]
    boundaries = np.array([anchors.column.right_at(y) for y in range(height)])
    if not np.isfinite(boundaries).all() or boundaries.min() <= 0 or boundaries.max() >= width:
        return None
    # Do not resample any retained ink. A white margin keeps the detector away
    # from the new image boundary without reintroducing a suffix.
    limits = np.ceil(boundaries).astype(int)
    cut_width = int(limits.max())
    cut = pixels[:, :cut_width].copy()
    cut[np.arange(cut_width)[None, :] >= limits[:, None]] = 255
    return np.pad(cut, ((0, 0), (0, 16), (0, 0)), constant_values=255)


def has_coded_prices(texts: list) -> bool:
    count = 0
    for text in texts:
        value = unicodedata.normalize("NFKC", text).strip()
        match = PRICE_BOX.fullmatch(value)
        if (match and match["code"]) or FLAGGED_ITEM_LINE.fullmatch(value):
            count += 1
    return count >= 2


def accept_price_retry(original: ReceiptRead, retry: ReceiptRead) -> ReceiptRead | None:
    before, after = original.anchors, retry.anchors
    if not should_retry(original) or before is None or after is None:
        return None
    # Re-read the printed check values as independent evidence. The cut may
    # damage a genuine final digit, or remove a row whose price lies further right.
    if (
        retry.receipt.detail_items is not None or retry.receipt.total_jpy != before.total
        or after.total != before.total or not after.total_certain
        or after.count != before.count or after.subtotal != before.subtotal
        or not matches_printed_subtotal(retry, before)
    ):
        return None
    # Reuse full-image labels for a one-to-one geometric match. Removing the
    # suffix can change the parser's grouping of labels on markdown rows, even
    # when the re-read prices are correct. Do not guess a label for an unmatched row.
    items = [item.model_copy(deep=True) for item in retry.receipt.items]
    if (
        (original.receipt.store or "").casefold() in {"seiyu", "西友"}
        and has_coded_prices(original.texts)
        and has_seiyu_department_column([item.name for item in items])
    ):
        for item in items:
            item.name = SEIYU_DEPARTMENT_PREFIX.sub("", unicodedata.normalize("NFKC", item.name).strip())
    if (
        len(original.item_positions) == len(original.receipt.items)
        and len(retry.item_positions) == len(items)
    ):
        for index, (center, height) in enumerate(retry.item_positions):
            matches = [
                old_index for old_index, (old_center, old_height) in enumerate(original.item_positions)
                if abs(center - old_center) <= max(4, min(height, old_height) * 0.65)
            ]
            if len(matches) != 1:
                continue
            old_index = matches[0]
            old_center, old_height = original.item_positions[old_index]
            # Require the match to be unique in both directions.
            if sum(
                abs(y - old_center) <= max(4, min(h, old_height) * 0.65)
                for y, h in retry.item_positions
            ) != 1:
                continue
            previous = original.receipt.items[old_index]
            if previous.kind == "product" and items[index].amount_jpy < 0:
                continue
            items[index] = previous.model_copy(update={"amount_jpy": items[index].amount_jpy})
    # Keep the prior header and validation status; changes remain draft suggestions.
    receipt = original.receipt.model_copy(update={"items": items})
    return ReceiptRead(receipt, retry.texts, retry.boxes, after, retry.item_positions)
