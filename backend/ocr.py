import asyncio
import re
import subprocess
import sys
import tempfile
import threading
import unicodedata
from dataclasses import dataclass
from datetime import date as Date
from pathlib import Path
from statistics import median
from time import monotonic
from typing import Protocol

from pydantic import BaseModel, Field

from backend.receipt_schemas import MAX_JPY, ItemInput

OCR_TIMEOUT_SECONDS = 10 * 60


class ReceiptData(BaseModel):
    store: str | None = Field(default=None, max_length=200)
    date: Date | None = None
    total_jpy: int | None = Field(default=None, strict=True, ge=0, le=MAX_JPY)
    items: list[ItemInput] = Field(default_factory=list, max_length=300)
    detail_items: list[ItemInput] | None = Field(default=None, max_length=300)


class OCRProvider(Protocol):
    name: str

    async def extract(self, image: bytes) -> ReceiptData: ...


class PaddleProvider:
    name = "paddle_cpu"

    def __init__(self):
        self.lock = threading.Lock()

    async def extract(self, image: bytes) -> ReceiptData:
        deadline = monotonic() + OCR_TIMEOUT_SECONDS
        return await asyncio.to_thread(self._extract, image, deadline)

    def _extract(self, image: bytes, deadline: float) -> ReceiptData:
        # Bound CPU concurrency and isolate inference so a stalled model can be killed.
        remaining = deadline - monotonic()
        if remaining <= 0 or not self.lock.acquire(timeout=remaining):
            raise TimeoutError
        try:
            return self._run_worker(image, deadline)
        finally:
            self.lock.release()

    def _run_worker(self, image: bytes, deadline: float) -> ReceiptData:
        with tempfile.TemporaryDirectory(prefix="household-ocr-") as work:
            input_path, output_path = Path(work) / "receipt.png", Path(work) / "result.json"
            input_path.write_bytes(image)
            remaining = deadline - monotonic()
            if remaining <= 0:
                raise TimeoutError
            try:
                subprocess.run(
                    [sys.executable, "-m", "backend.ocr_worker", str(input_path), str(output_path)],
                    check=True,
                    timeout=remaining,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    creationflags=subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0,
                )
            except subprocess.CalledProcessError:
                # Keep the first pass if the optional name retry exits with an error.
                if not output_path.is_file():
                    raise
            return ReceiptData.model_validate_json(output_path.read_text(encoding="utf-8"))


@dataclass(frozen=True)
class PriceGlyphs:
    y: float
    edges: tuple[tuple[float, float], ...]


def group_lines(texts, boxes, price_glyphs=None) -> list[str]:
    """Join text and price boxes on the same visual row before parsing."""
    rows = []
    tokens = (
        ((value, box, None) for value, box in zip(texts, boxes, strict=True))
        if price_glyphs is None
        else zip(texts, boxes, price_glyphs, strict=True)
    )
    for value, box, glyphs in sorted(tokens, key=lambda token: token[1][1]):
        x1, y1, x2, y2 = map(float, box)
        center, height = (y1 + y2) / 2, max(y2 - y1, 1)
        row = next(
            (row for row in rows if abs(row[0] - center) <= min(row[1], height) * 0.45), None
        )
        if row is None:
            row = [center, height, []]
            rows.append(row)
        row[2].append((x1, x2, str(value), glyphs))
    ordered = [sorted(row[2], key=lambda token: token[:3]) for row in rows]
    return apply_price_column(
        [[token[:3] for token in row] for row in ordered],
        [[token[3] for token in row] for row in ordered],
    )


DINING_ITEM_NAME = "外食"
DINING_HEADER = re.compile(r"鉄板焼き(?:ダイニング)?|居酒屋|レストラン|(?:寿司|焼肉|喫茶)店")
DINING_KIND = re.compile(r"ダイニング|焼肉|寿司|ラーメン|食堂|喫茶|カフェ")
GUEST_COUNT = re.compile(
    r"(?:\b[1-9]\d{0,2}\s*名様|(?:ご利用人数|ご人数|人数|客数)\s*:?\s*0*[1-9]\d{0,2}\s*(?:名様?|人)?)\s*$"
)
TABLE_SERVICE = re.compile(r"卓番|テーブル番号")
RETAIL_HEADER = re.compile(r"スーパー|コンビニ|ドラッグストア|百貨店")
DATE_PATTERN = re.compile(r"(20\d{2})\s*[年/.-]\s*(\d{1,2})\s*[月/.-]\s*(\d{1,2})\s*日?")
TOTAL_LABEL = r"(?:(?:お買上げ?|税込|総)?合\s*[計计]|合\s*十)"
PAYMENT_LABEL = (
    r"(?:クレジット(?:カード)?|(?:カード|電子マネー|QUICPay|現金)(?:支払|払い)?|PayPay)"
)
TOTAL_LINE = re.compile(rf"^(?P<label>{TOTAL_LABEL})(?![^\d\s:¥\\])", re.I)
SETTLEMENT_TOTAL_LINE = re.compile(r"^決済\s*合\s*[計计](?![^\d\s:¥\\])")
PAYMENT_LINE = re.compile(rf"^{PAYMENT_LABEL}(?![^\d\s:¥\\])", re.I)
YEN_VALUE = re.compile(
    r"^\s*:?\s*[¥\\]?\s*(?P<amount>[0-9]{1,3}(?:[,.]\s*[0-9]{3})+|[0-9]+)\s*円?\s*$"
)


def line_amount(pattern: re.Pattern[str], line: str) -> tuple[int, bool] | None:
    label = pattern.match(line)
    if not label:
        return None
    price = YEN_VALUE.fullmatch(line[label.end() :])
    if not price:
        return None
    printed = price["amount"]
    digits = re.sub(r"[^0-9]", "", printed).lstrip("0") or "0"
    if len(digits) > len(str(MAX_JPY)) or int(digits) > MAX_JPY:
        return None
    certain = "." not in printed and "十" not in label[0]
    return int(digits), certain


def recognized_total(lines: list[str]) -> int | None:
    totals, uncertain, payments, settlements = set(), set(), set(), set()
    for line in lines:
        if (candidate := line_amount(TOTAL_LINE, line)) is not None:
            amount, certain = candidate
            (totals if certain else uncertain).add(amount)
        if (payment := line_amount(PAYMENT_LINE, line)) is not None and payment[1]:
            payments.add(payment[0])
        if (settlement := line_amount(SETTLEMENT_TOTAL_LINE, line)) is not None and settlement[1]:
            settlements.add(settlement[0])
    if len(totals) == 1:
        return next(iter(totals))
    if not totals and len(uncertain) == 1 and (payments == uncertain or settlements == uncertain):
        return next(iter(uncertain))
    return None


SUBTOTAL_LINE = re.compile(r"^(?:税抜)?小計(?=[\s:¥0-9]|$)")
PRICE_BOX = re.compile(r"^¥\s*(?P<digits>[0-9]{1,3}(?:,[0-9]{3})+|[0-9]+)\s*(?P<code>[A-Z])?$")
TAX_INCLUDED_PRICE = re.compile(r"(¥\s*[0-9][0-9,]*)\s*内$")
STORE_CONTACT = re.compile(r"^(?P<store>[^\d¥:]{2,80}店)\s+(?:TEL|電話)", re.I)
QUANTITY_COUNT = re.compile(r"\b([0-9]{1,3})\s*点(?=\s|¥|$)")
SEIYU_DEPARTMENT_PREFIX = re.compile(r"^(?:※\s*)?[0-9]{2}(?:\s+(?=\w)|(?=[^\W\d_]))")


@dataclass
class ColumnItem:
    row: int
    label: str
    amount: int | None
    code: bool
    value: str
    glyphs: PriceGlyphs | None


def receipt_price(value: str) -> int | None:
    price = PRICE_BOX.fullmatch(value)
    if price is None:
        return None
    digits = price["digits"].replace(",", "").lstrip("0") or "0"
    if len(digits) > len(str(MAX_JPY)) or int(digits) > MAX_JPY:
        return None
    return int(digits)


def digit_end(value: str) -> int:
    match = re.match(r"¥[0-9][0-9,]*[0-9]|¥[0-9]", value)
    return match.end() if match else 0


def digit_tolerance(glyphs: PriceGlyphs, end: int) -> float:
    return max(2, 0.55 * median(right - left for left, right in glyphs.edges[1:end]))


def aligned_amounts(
    items: list[ColumnItem],
    total_glyphs: PriceGlyphs | None,
    total_right: float,
    subtotal_glyphs: PriceGlyphs | None,
    subtotal: int,
) -> dict[int, int] | None:
    """Accept a trim only when it is supported by the print and reconciles the subtotal."""
    if (
        total_glyphs is None
        or subtotal_glyphs is None
        or not subtotal_glyphs.edges
        or total_glyphs.y <= subtotal_glyphs.y
    ):
        return None
    total_x = total_glyphs.edges[-1][1] if total_glyphs.edges else total_right
    subtotal_x = subtotal_glyphs.edges[-1][1]
    subtotal_tolerance = digit_tolerance(subtotal_glyphs, len(subtotal_glyphs.edges))
    known = []
    for item in items:
        end = digit_end(item.value)
        if item.glyphs is not None and end:
            known.append((item, end, item.glyphs.edges[end - 1][1]))
    # A recognized nonnumeric suffix exposes the last digit even on a slanted receipt.
    slopes = [
        (x - subtotal_x) / (item.glyphs.y - subtotal_glyphs.y)
        for item, end, x in known
        if end < len(item.value) and item.glyphs.y < subtotal_glyphs.y
    ]
    slope = (
        median(slopes)
        if slopes
        else (total_x - subtotal_x) / (total_glyphs.y - subtotal_glyphs.y)
    )

    def column(y):
        return subtotal_x + slope * (y - subtotal_glyphs.y)

    # The total may use a larger font, and glyphs such as 1 have side bearings.
    if abs(column(total_glyphs.y) - total_x) > 2 * subtotal_tolerance:
        return None
    agreeing_rows = sum(
        abs(column(item.glyphs.y) - x) <= digit_tolerance(item.glyphs, end)
        for item, end, x in known
    )
    if agreeing_rows < 2:
        return None
    corrections = {}
    amounts = []
    for item in items:
        amount = item.amount
        glyphs = item.glyphs
        if glyphs is not None:
            boundary = column(glyphs.y)
            end = digit_end(item.value)
            tolerance = digit_tolerance(glyphs, end)
            candidates = [
                index
                for index in range(2, len(item.value))
                if item.value[index - 1].isdigit()
                and abs(glyphs.edges[index - 1][1] - boundary) <= tolerance
                and glyphs.edges[index][0] >= boundary - tolerance / 2
                and all(
                    (left + right) / 2 > boundary + tolerance
                    for left, right in glyphs.edges[index:]
                )
            ]
            if len(candidates) == 1:
                trimmed = receipt_price(item.value[:candidates[0]])
                if trimmed is not None and trimmed != amount:
                    amount = trimmed
                    corrections[item.row] = amount
        if amount is None:
            return None
        amounts.append(amount)
    return corrections if corrections and sum(amounts) == subtotal else None


def apply_price_column(rows, glyph_rows=None) -> list[str]:
    """Use the receipt's total to locate its price column without cropping other text."""
    lines = [" ".join(text for _, _, text in row) for row in rows]
    normalized = [
        unicodedata.normalize("NFKC", line).translate(str.maketrans("值", "値")) for line in lines
    ]
    total = recognized_total(normalized)
    if total is None:
        return lines

    for total_row, line in enumerate(normalized):
        candidate = line_amount(TOTAL_LINE, line)
        if candidate is not None and candidate[0] == total and len(rows[total_row]) >= 2:
            left, right, token = rows[total_row][-1]
            if YEN_VALUE.fullmatch(unicodedata.normalize("NFKC", token)):
                break
    else:
        return lines

    # The total is often set in a larger font. Allow modest offsets, while rejecting
    # a central amount such as the old price printed beside a markdown.
    tolerance = 1.5 * (right - left) / max(len(token.strip()), 1)
    subtotal_row = next(
        (index for index, line in enumerate(normalized[:total_row]) if SUBTOTAL_LINE.match(line)),
        total_row,
    )
    items = []
    merged_labels = {}
    for index, row in enumerate(rows[:subtotal_row]):
        if len(row) < 2:
            continue
        left_parts = row[:-1]
        value = unicodedata.normalize("NFKC", row[-1][2]).strip()
        glyphs = glyph_rows[index][-1] if glyph_rows is not None else None
        amount_right = row[-1][1]
        detached_code = bool(re.fullmatch(r"[A-Z]", value))
        if detached_code and len(row) >= 3 and row[-1][0] - row[-2][1] <= tolerance:
            value = unicodedata.normalize("NFKC", row[-2][2]).strip() + value
            left_parts = row[:-2]
            glyphs = None
        price = PRICE_BOX.fullmatch(value)
        amount = receipt_price(value)
        compact = "".join(value.split())
        if glyphs is not None and (len(compact) != len(glyphs.edges) or not digit_end(compact)):
            glyphs = None
        if (amount is None and glyphs is None) or abs(amount_right - right) > tolerance:
            continue
        label = " ".join(text for _, _, text in left_parts)
        previous_is_priced = items and items[-1].row == index - 1
        if (
            normalized[index].startswith("値下")
            and index > 0
            and not previous_is_priced
            and not re.search(r"[¥][\d,]|税|小計|合計|日付", normalized[index - 1])
            and re.search(r"[ぁ-んァ-ン一-龯]", normalized[index - 1])
        ):
            label = lines[index - 1]
            merged_labels[index] = index - 1
        items.append(
            ColumnItem(index, label, amount, bool(price and price["code"]), compact, glyphs)
        )

    corrections = None
    if glyph_rows is not None and subtotal_row < total_row:
        subtotal = line_amount(
            re.compile(r"^(?:税抜)?小計\s*(?:[0-9]{1,3}\s*点)?"), normalized[subtotal_row]
        )
        count = QUANTITY_COUNT.search(normalized[subtotal_row])
        if subtotal and count and int(count[1]) == len(items):
            corrections = aligned_amounts(
                items, glyph_rows[total_row][-1], right, glyph_rows[subtotal_row][-1], subtotal[0]
            )
    if corrections:
        for item in items:
            item.amount = corrections.get(item.row, item.amount)
    items = [item for item in items if item.amount is not None]
    if not corrections and sum(item.code for item in items) < 2:
        return lines

    # On this store's coded price layout, the recurring leading two-digit field
    # is a department number. Leave numeric product names on other layouts alone.
    seiyu_layout = any(line.strip().casefold() in {"seiyu", "西友"} for line in normalized[:6])
    labels = [unicodedata.normalize("NFKC", item.label).strip() for item in items]
    has_department_column = seiyu_layout and sum(
        SEIYU_DEPARTMENT_PREFIX.match(label) is not None for label in labels
    ) >= max(3, len(labels) * 0.75)
    for item in items:
        if item.row in merged_labels:
            lines[merged_labels[item.row]] = ""
        label = item.label
        if has_department_column:
            label = SEIYU_DEPARTMENT_PREFIX.sub("", unicodedata.normalize("NFKC", label).strip())
        lines[item.row] = f"{label} ¥{item.amount}"
    return lines


def parse_lines(lines: list[str]) -> ReceiptData:
    """Conservative draft parser. Never invent adjustments to reconcile totals."""
    # Common glyph variants in Japanese model output (not a money correction).
    variants = str.maketrans("內稅值", "内税値")
    normalized = [
        unicodedata.normalize("NFKC", line).translate(variants).strip()
        for line in lines
        if line.strip()
    ]
    result = ReceiptData(total_jpy=recognized_total(normalized))
    header_end = next(
        (index for index, line in enumerate(normalized) if DATE_PATTERN.search(line)), 6
    )
    header = normalized[: min(header_end, 6)]
    header_text = " ".join(header)
    dining = bool(
        not RETAIL_HEADER.search(header_text)
        and (
            any(GUEST_COUNT.search(line) and "¥" not in line for line in normalized[:16])
            or DINING_HEADER.search(header_text)
            or (DINING_KIND.search(header_text) and TABLE_SERVICE.search(" ".join(normalized[:16])))
        )
    )
    amount_pattern = re.compile(r"^(.*?)\s+[¥￥]?\s*(-?[\d,]+)\s*円?\s*[*※]?$")
    seen_total = False
    seen_subtotal = False
    for line in normalized:
        found_date = DATE_PATTERN.search(line)
        if found_date:
            try:
                result.date = Date(*map(int, found_date.groups()))
            except ValueError:
                pass
            continue
        if re.search(
            r"TEL|電話|領収|レシート|登録番号|伝票番号|取引\s*(?:ID|No\.?|番号)|^TC#|^#\s*\d|"
            r"\d{2,4}-\d{2,4}-\d{3,4}",
            line,
            re.I,
        ):
            continue
        if TOTAL_LINE.match(line):
            seen_total = seen_total or line_amount(TOTAL_LINE, line) is not None
            continue
        if PAYMENT_LINE.match(line) or SETTLEMENT_TOTAL_LINE.match(line):
            continue
        if SUBTOTAL_LINE.match(line):
            seen_subtotal = True
            continue
        match = amount_pattern.match(TAX_INCLUDED_PRICE.sub(r"\1", line))
        if match:
            name, raw = match.groups()
            digits = raw.removeprefix("-").replace(",", "").lstrip("0") or "0"
            if len(digits) > len(str(MAX_JPY)) or int(digits) > MAX_JPY:
                continue
            amount = (-1 if raw.startswith("-") else 1) * int(digits)
            compact = "".join(name.split())
            if re.search(
                r"小計|税|対象|預り|預かり|釣り|釣銭|現金|クレジット|ポイント|点数|残高", compact
            ):
                continue
            if seen_total:
                continue
            if re.search(r"値引|割引", compact):
                # Keep the printed sign. A positive discount requires manual correction.
                kind = "adjustment"
            else:
                kind = "product"
            if seen_subtotal and kind == "product":
                continue
            if name.strip() and (amount >= 0 or kind == "adjustment"):
                result.items.append(ItemInput(name=name.strip(), amount_jpy=amount, kind=kind))
        elif result.store is None and not re.search(r"\d", line):
            result.store = line[:200]
    if result.store in {None, "激安の殿堂"}:
        for line in normalized[: min(header_end, 16)]:
            if match := STORE_CONTACT.match(line):
                result.store = match["store"]
                break
    if dining and result.total_jpy is not None:
        if len(header) > 1 and result.store == header[0] and DINING_HEADER.fullmatch(header[0]):
            next_line = header[1]
            if not re.search(r"\d|領収|TEL|電話", next_line, re.I):
                result.store = next_line[:200]
        result.detail_items = result.items
        result.items = [ItemInput(name=DINING_ITEM_NAME, amount_jpy=result.total_jpy)]
    return ReceiptData.model_validate(result.model_dump())
