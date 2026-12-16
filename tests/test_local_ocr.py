"""Opt-in integration test: RUN_LOCAL_OCR=1 uv run --extra ocr pytest this_file -q."""

import asyncio
import io
import os
from datetime import date

import pytest
from PIL import Image, ImageDraw, ImageFont

from backend.ocr import PaddleProvider


def test_name_retry_requires_agreement_and_retains_printed_digits():
    pytest.importorskip("cv2")
    from backend.receipt_name_retry import agreed_name

    color = {"rec_text": "コンブダシ 7ホン", "rec_score": 0.91}
    assert agreed_name("コンブダシフホン", color, {**color, "rec_text": "コンブダシ7ホン"}) == (
        "コンブダシ 7ホン"
    )
    assert agreed_name("コンブダシフホン", color, {**color, "rec_text": "コンブダシ1ホン"}) is None
    assert agreed_name("コンブダシフホン", color, {**color, "rec_score": 0.62}) is None


@pytest.mark.skipif(os.environ.get("RUN_LOCAL_OCR") != "1", reason="Local OCR opt-in required")
@pytest.mark.parametrize("rotated", [False, True], ids=["png", "jpeg-exif"])
def test_installed_local_provider_with_synthetic_receipt(rotated):
    image = Image.new("RGB", (700, 420), "white")
    draw = ImageDraw.Draw(image)
    font = ImageFont.load_default(size=44)
    for index, line in enumerate(["Market", "2026/11/30", "Milk      300"]):
        draw.text((50, 40 + index * 110), line, fill="black", font=font)
    output = io.BytesIO()
    if rotated:
        exif = Image.Exif()
        exif[274] = 6  # Display the stored landscape pixels rotated 90 degrees clockwise.
        image.transpose(Image.Transpose.ROTATE_90).save(output, format="JPEG", exif=exif)
    else:
        image.save(output, format="PNG")
    result = asyncio.run(PaddleProvider().extract(output.getvalue()))
    assert result.date == date(2026, 11, 30)
    assert any(item.name.casefold() == "milk" and item.amount_jpy == 300 for item in result.items)
