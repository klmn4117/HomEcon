"""Subprocess entry point for optional local CPU OCR; never called at import time."""

import os
import sys
from pathlib import Path

from backend.ocr import (
    ReceiptData,
    corroborated_row_slope,
    estimate_row_slope,
    group_lines,
    parse_lines,
)


def cpu_threads() -> int:
    try:
        value = int(os.getenv("HOUSEHOLD_OCR_CPU_THREADS", "2"))
    except ValueError:
        return 2
    return value if 1 <= value <= 8 else 2


def main():
    # Paddle's native loader on Windows cannot open model files via Japanese
    # absolute paths. Keep its model cache relative to the working directory.
    os.environ.setdefault("PADDLE_PDX_CACHE_HOME", "data/ocr-models")
    import numpy as np

    from backend.ocr_cpu_windows import prefer_performance_cores

    prefer_performance_cores(cpu_threads())
    from paddleocr import PaddleOCR
    from PIL import Image, ImageOps

    from backend.receipt_crop import prepare_receipt
    from backend.receipt_name_retry import retry_seiyu_names

    provider = PaddleOCR(
        lang="japan",
        ocr_version="PP-OCRv5",
        device="cpu",
        use_doc_orientation_classify=False,
        use_doc_unwarping=False,
        use_textline_orientation=False,
        enable_mkldnn=False,
        cpu_threads=cpu_threads(),
    )
    # Read Unicode input paths through Pillow rather than OpenCV's native file loader.
    with Image.open(sys.argv[1]) as image:
        prepared = prepare_receipt(np.asarray(ImageOps.exif_transpose(image).convert("RGB")))
    pixels = prepared.pixels[:, :, ::-1].copy()
    receipt, texts, boxes = recognize(
        provider, pixels, clipped_top=prepared.clipped_top, clipped_bottom=prepared.clipped_bottom
    )
    output = Path(sys.argv[2])
    save_result(output, receipt)
    if prepared.rotated and (receipt.date is None or receipt.total_jpy is None):
        reversed_pixels = pixels[::-1, ::-1].copy()
        candidate, new_texts, new_boxes = recognize(
            provider,
            reversed_pixels,
            clipped_top=prepared.clipped_bottom,
            clipped_bottom=prepared.clipped_top,
        )
        if candidate.date is not None and candidate.total_jpy is not None:
            receipt, texts, boxes = candidate, new_texts, new_boxes
            pixels = reversed_pixels
            save_result(output, receipt)
    if retry_seiyu_names(receipt, texts, boxes, pixels, cpu_threads()):
        save_result(output, receipt)


def recognize(provider, pixels, *, clipped_top=False, clipped_bottom=False):
    from backend.receipt_price_geometry import locate_price_glyphs

    # The detector may use a smaller image. Recognition crops the original pixels.
    height, width = pixels.shape[:2]
    detection_limit = max(1600, round(640 * max(height, width) / min(height, width)))
    texts, boxes, polygons = [], [], []
    for result in provider.predict(
        pixels, text_det_limit_side_len=detection_limit, text_det_limit_type="max"
    ):
        edge_margin = max(2, round(min(height, width) * 0.012))
        for text, box, polygon in zip(
            result["rec_texts"], result["rec_boxes"], result["rec_polys"], strict=True
        ):
            # An OCR token ending at the framing boundary can contain only part
            # of a date or price. Never promote it to a suggested value.
            if (clipped_top and box[1] < edge_margin) or (
                clipped_bottom and box[3] >= height - edge_margin
            ):
                continue
            texts.append(text)
            boxes.append(box)
            polygons.append(polygon)
    glyphs = locate_price_glyphs(pixels, texts, polygons)
    row_slope = corroborated_row_slope(texts, boxes)
    if row_slope is None:
        row_slope = estimate_row_slope(polygons)
    lines = group_lines(texts, boxes, glyphs, row_slope=row_slope)
    receipt = parse_lines(lines)
    if clipped_top:
        # Without a complete header, the first readable text may be an item.
        receipt.store = None
    return receipt, texts, boxes


def save_result(path: Path, receipt: ReceiptData):
    staging = path.with_suffix(".tmp")
    staging.write_text(receipt.model_dump_json(), encoding="utf-8")
    staging.replace(path)


if __name__ == "__main__":
    main()
