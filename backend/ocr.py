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
            except subprocess.TimeoutExpired:
                # A bounded, optional price retry must not discard a completed first pass.
                # The marker is written only after ordinary recognition has finished.
                if not output_path.with_suffix(".optional").is_file() or not output_path.is_file():
                    raise
            except subprocess.CalledProcessError:
                # Keep the first pass if an optional retry exits with an error.
                if not output_path.is_file():
                    raise
            return ReceiptData.model_validate_json(output_path.read_text(encoding="utf-8"))


@dataclass(frozen=True)
class PriceGlyphs:
    y: float
    edges: tuple[tuple[float, float], ...]


def estimate_row_slope(polygons) -> float:
    """Estimate a common text baseline from reliable, wide OCR polygons."""
    slopes = []
    for corners in polygons:
        if len(corners) != 4:
            continue
        upper_left, upper_right, lower_right, lower_left = corners
        dx = (upper_right[0] - upper_left[0] + lower_right[0] - lower_left[0]) / 2
        dy = (upper_right[1] - upper_left[1] + lower_right[1] - lower_left[1]) / 2
        height = max(lower_left[1] - upper_left[1], lower_right[1] - upper_right[1], 1)
        if dx < max(30, 1.8 * height):
            continue
        slope = float(dy / dx)
        if abs(slope) <= 0.22:
            slopes.append(slope)
    if len(slopes) < 3:
        return 0.0
    center = median(slopes)
    consistent = [slope for slope in slopes if abs(slope - center) <= 0.025]
    if len(consistent) < max(3, len(slopes) * 0.65):
        return 0.0
    return median(consistent)


@dataclass
class VisualRow:
    centers: list[float]
    heights: list[float]
    tokens: list[tuple[float, float, str, PriceGlyphs | None]]

    @property
    def center(self) -> float:
        return median(self.centers)

    @property
    def height(self) -> float:
        return median(self.heights)


def group_rows(texts, boxes, price_glyphs=None, *, row_slope: float = 0.0):
    """Join OCR tokens by their centers on the same deskewed baseline."""
    raw = (
        ((value, box, None) for value, box in zip(texts, boxes, strict=True))
        if price_glyphs is None
        else zip(texts, boxes, price_glyphs, strict=True)
    )
    tokens = []
    for value, box, glyphs in raw:
        x1, y1, x2, y2 = map(float, box)
        center = (y1 + y2) / 2 - row_slope * (x1 + x2) / 2
        # A long tilted box is taller than the characters. Don't let its
        # axis-aligned bounding box swallow the neighboring printed row.
        height = max(y2 - y1 - abs(row_slope) * (x2 - x1), 1)
        tokens.append((center, height, (x1, x2, str(value), glyphs)))
    rows: list[VisualRow] = []
    for center, height, token in sorted(tokens, key=lambda value: value[0]):
        matches = [
            (abs(row.center - center), row)
            for row in rows
            if abs(row.center - center) <= min(row.height, height) * 0.45
        ]
        if matches:
            row = min(matches, key=lambda match: match[0])[1]
            row.centers.append(center)
            row.heights.append(height)
            row.tokens.append(token)
        else:
            rows.append(VisualRow([center], [height], [token]))
    ordered = [sorted(row.tokens, key=lambda token: token[:3]) for row in rows]
    return (
        [[token[:3] for token in row] for row in ordered],
        [[token[3] for token in row] for row in ordered],
        [(row.center, row.height) for row in rows],
    )


def group_lines(texts, boxes, price_glyphs=None, *, row_slope: float = 0.0) -> list[str]:
    rows, glyphs, _ = group_rows(texts, boxes, price_glyphs, row_slope=row_slope)
    return apply_price_column(rows, glyphs)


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
PAYMENT_LABEL = r"(?:クレジット(?:カード)?|(?:カード|電子マネー|QUICPay|現金)(?:支払|払い)?|PayPay)"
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


def corroborated_row_slope(texts, boxes) -> float | None:
    """Align separated total and payment labels to two matching printed prices."""
    anchors = {"total": [], "payment": []}
    prices = []
    for index, (text, box) in enumerate(zip(texts, boxes, strict=True)):
        label = unicodedata.normalize("NFKC", text).strip()
        x1, y1, x2, y2 = map(float, box)
        center = ((x1 + x2) / 2, (y1 + y2) / 2)
        if TOTAL_LINE.fullmatch(label):
            anchors["total"].append(center)
        elif PAYMENT_LINE.fullmatch(label):
            anchors["payment"].append(center)
        elif label.startswith("¥"):
            parsed = line_amount(TOTAL_LINE, f"合計 {label}")
            if parsed and parsed[1]:
                prices.append((index, *center, parsed[0]))

    slopes = []
    for total in anchors["total"]:
        for payment in anchors["payment"]:
            separation = payment[1] - total[1]
            if separation <= 0:
                continue
            for i, tx, ty, amount in prices:
                total_dx = tx - total[0]
                if total_dx <= 0 or abs(ty - total[1]) > 0.22 * total_dx:
                    continue
                first = (ty - total[1]) / total_dx
                for j, px, py, paid in prices:
                    if i == j or paid != amount or abs(px - tx) > 0.10 * total_dx:
                        continue
                    if abs((py - ty) - separation) > max(3, 0.30 * separation):
                        continue
                    payment_dx = px - payment[0]
                    if payment_dx <= 0:
                        continue
                    second = (py - payment[1]) / payment_dx
                    if abs(first - second) <= 0.022:
                        slopes.append((first + second) / 2)
    if not slopes or max(slopes) - min(slopes) > 0.025:
        return None
    return median(slopes)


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


SUBTOTAL_LINE = re.compile(r"^(?:税抜\s*)?小\s*[計计](?=[\s:¥0-9]|$)")
# 小十 is an observed OCR substitution. Require the printed item count so a
# product name that happens to start with those characters is not a subtotal.
OCR_SUBTOTAL_LINE = re.compile(r"^(?:税抜\s*)?小\s*十\s*[0-9]{1,3}\s*点(?=[\s:¥0-9]|$)")
# Reading a subtotal amount also needs the printed item count. The label
# can contain the same OCR substitution used when excluding summary rows.
SUBTOTAL_AMOUNT_LABEL = re.compile(
    r"^(?:税抜\s*)?小\s*[計计十]\s*(?P<count>[0-9]{1,3})\s*点"
)
TAX_BREAKDOWN_LABEL = re.compile(
    r"(?:(?:(?:内|外)?(?:消費)?税(?:額|等)?)?"
    r"[0-9]{1,2}(?:\.[0-9]+)?%(?:対象(?:額|税額)?|課税(?:対象)?|内税|外税|税額|消費税)?"
    r"(?:[0-9]{1,3}点)?|(?:内|外)?(?:消費)?税(?:額|等)?)"
)
CHECKOUT_LABEL = re.compile(
    r"(?:お)?(?:預り|預かり|釣り|釣銭|現金(?:支払|払い)?|クレジット(?:カード)?|"
    r"ポイント(?:利用|支払|残高|加算)?|点数|残高)(?:金額|額)?"
)


def is_subtotal_line(line: str) -> bool:
    return bool(SUBTOTAL_LINE.match(line) or OCR_SUBTOTAL_LINE.match(line))


def is_summary_label(label: str) -> bool:
    compact = "".join(label.split()).strip("()[]:：")
    return bool(TAX_BREAKDOWN_LABEL.fullmatch(compact) or CHECKOUT_LABEL.fullmatch(compact))


PRICE_BOX = re.compile(r"^¥\s*(?P<digits>[0-9]{1,3}(?:,[0-9]{3})+|[0-9]+)\s*(?P<code>[A-Z])?$")
FLAGGED_ITEM_LINE = re.compile(
    r"^(?P<name>.+?)\s*¥\s*(?P<amount>[0-9]+(?:,[0-9]{3})*)\s*[A-Z]\s*[*※]?$"
)
TAX_INCLUDED_PRICE = re.compile(r"(¥\s*[0-9][0-9,]*)\s*内$")
STORE_CONTACT = re.compile(r"^(?P<store>[^\d¥:]{2,80}店)\s+(?:TEL|電話)", re.I)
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


@dataclass(frozen=True)
class PriceColumn:
    total_right: float
    total_y: float
    slope: float

    def right_at(self, y: float) -> float:
        return self.total_right + self.slope * (y - self.total_y)


def price_column(
    total: PriceGlyphs | None, total_right: float, subtotal: PriceGlyphs | None
) -> PriceColumn | None:
    if total is None or not total.edges or subtotal is None or not subtotal.edges:
        return None
    distance = total.y - subtotal.y
    if distance <= 0:
        return None
    # Start at the printed total and use the subtotal only to estimate drift.
    # A majority of detached or fused tax codes must not move the column.
    slope = (total_right - subtotal.edges[-1][1]) / distance
    if abs(slope) > 0.25:
        return None
    return PriceColumn(total_right, total.y, slope)


def amount_before_suffix(value: str, glyphs: PriceGlyphs, boundary: float) -> int | None:
    tolerance = digit_tolerance(glyphs, digit_end(value))
    candidates = [
        index
        for index in range(2, len(value))
        if value[index - 1].isdigit()
        and abs(glyphs.edges[index - 1][1] - boundary) <= tolerance
        and glyphs.edges[index][0] >= boundary - tolerance / 2
        and all(
            (left + right) / 2 > boundary + tolerance
            for left, right in glyphs.edges[index:]
        )
    ]
    return receipt_price(value[:candidates[0]]) if len(candidates) == 1 else None


def aligned_amounts(
    items: list[ColumnItem], column: PriceColumn, subtotal: int
) -> dict[int, int] | None:
    """Accept a trim only when it is supported by the print and reconciles the subtotal."""
    agreeing_rows = 0
    corrections = {}
    amounts = []
    for item in items:
        amount = item.amount
        glyphs = item.glyphs
        if glyphs is not None:
            boundary = column.right_at(glyphs.y)
            end = digit_end(item.value)
            trimmed = amount_before_suffix(item.value, glyphs, boundary)
            if trimmed is not None and trimmed != amount:
                amount = trimmed
                corrections[item.row] = amount
            elif abs(glyphs.edges[end - 1][1] - boundary) <= digit_tolerance(glyphs, end):
                agreeing_rows += 1
        if amount is None:
            return None
        amounts.append(amount)

    # A short receipt can have one clean anchor and one geometrically supported trim.
    if not agreeing_rows or not corrections or sum(amounts) != subtotal:
        return None
    return corrections


def price_digit_right(value: str, left: float, right: float, glyphs: PriceGlyphs | None) -> float:
    compact = "".join(unicodedata.normalize("NFKC", value).split())
    end = digit_end(compact)
    if glyphs is not None and end and len(glyphs.edges) == len(compact):
        return glyphs.edges[end - 1][1]
    # Without glyph positions, apply a one-character bound only to an
    # explicit letter suffix. Inferred suffix digits still require geometry.
    if end and PRICE_BOX.fullmatch(compact) and re.search(r"[A-Z]$", compact):
        return right - (right - left) / len(compact)
    return right


@dataclass(frozen=True)
class PriceAnchors:
    total: int
    total_row: int
    subtotal_row: int
    subtotal: tuple[int, bool] | None
    count: int | None
    total_right: float
    tolerance: float
    column: PriceColumn | None
    total_certain: bool

    @property
    def reliable(self) -> bool:
        return bool(
            self.total_certain and self.column is not None and self.subtotal is not None
            and self.subtotal[1] and 0 < (self.count or 0) <= 300
            and 0 <= self.subtotal[0] <= self.total
        )


def locate_price_anchors(rows, glyph_rows, normalized) -> PriceAnchors | None:
    total = recognized_total(normalized)
    if total is None:
        return None
    for total_row, line in enumerate(normalized):
        candidate = line_amount(TOTAL_LINE, line)
        if candidate is not None and candidate[0] == total and len(rows[total_row]) >= 2:
            left, right, token = rows[total_row][-1]
            if YEN_VALUE.fullmatch(unicodedata.normalize("NFKC", token)):
                break
    else:
        return None
    total_glyphs = glyph_rows[total_row][-1] if glyph_rows is not None else None
    total_right = price_digit_right(token, left, right, total_glyphs)
    tolerance = 1.5 * (right - left) / max(len(token.strip()), 1)
    subtotal_row = next(
        (index for index, line in enumerate(normalized[:total_row]) if is_subtotal_line(line)),
        total_row,
    )
    subtotal = None
    count = None
    column = None
    if glyph_rows is not None and subtotal_row < total_row:
        subtotal_text = normalized[subtotal_row]
        subtotal = line_amount(SUBTOTAL_AMOUNT_LABEL, subtotal_text)
        subtotal_label = SUBTOTAL_AMOUNT_LABEL.match(subtotal_text)
        if subtotal is not None and subtotal_label is not None:
            count = int(subtotal_label["count"])
            column = price_column(total_glyphs, total_right, glyph_rows[subtotal_row][-1])
    return PriceAnchors(
        total, total_row, subtotal_row, subtotal, count, total_right, tolerance, column, candidate[1]
    )


def normalized_rows(rows) -> list[str]:
    return [
        unicodedata.normalize("NFKC", " ".join(text for _, _, text in row))
        .translate(str.maketrans("值", "値")) for row in rows
    ]


def apply_price_column(rows, glyph_rows=None) -> list[str]:
    """Use the receipt's total to locate its price column without cropping other text."""
    lines = [" ".join(text for _, _, text in row) for row in rows]
    normalized = normalized_rows(rows)
    anchors = locate_price_anchors(rows, glyph_rows, normalized)
    if anchors is None:
        return lines
    subtotal_row = anchors.subtotal_row
    subtotal, count, column = anchors.subtotal, anchors.count, anchors.column
    total_right, tolerance = anchors.total_right, anchors.tolerance

    items = []
    merged_labels = {}
    for index, row in enumerate(rows[:subtotal_row]):
        if len(row) < 2:
            continue
        left_parts = row[:-1]
        price_left, price_right, raw = row[-1]
        value = unicodedata.normalize("NFKC", raw).strip()
        glyphs = glyph_rows[index][-1] if glyph_rows is not None else None
        reference = glyphs
        amount_right = price_digit_right(value, price_left, price_right, glyphs)
        detached_code = bool(re.fullmatch(r"[A-Z]", value))
        if detached_code and len(row) >= 3 and price_left - row[-2][1] <= tolerance:
            number_left, number_right, number = row[-2]
            number_glyphs = glyph_rows[index][-2] if glyph_rows is not None else None
            reference = number_glyphs
            amount_right = price_digit_right(number, number_left, number_right, number_glyphs)
            value = unicodedata.normalize("NFKC", number).strip() + value
            left_parts = row[:-2]
            glyphs = None
        price = PRICE_BOX.fullmatch(value)
        amount = receipt_price(value)
        compact = "".join(value.split())
        if glyphs is not None and (len(compact) != len(glyphs.edges) or not digit_end(compact)):
            glyphs = None
        boundary = (
            column.right_at(reference.y) if column is not None and reference is not None else total_right
        )
        suffix_candidate = (
            column is not None
            and glyphs is not None
            and amount_before_suffix(compact, glyphs, boundary) is not None
        )
        if abs(amount_right - boundary) > tolerance and not suffix_candidate:
            # Don't let the text-only tax-suffix fallback reintroduce a price
            # that geometry placed in a different column.
            if price is not None and price["code"] and glyphs is not None:
                lines[index] = ""
            continue
        if amount is None and glyphs is None:
            continue
        label = " ".join(text for _, _, text in left_parts)
        if is_summary_label(label) or is_subtotal_line(label):
            continue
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

    corrections = (
        aligned_amounts(items, column, subtotal[0])
        if column is not None and subtotal is not None and count == len(items)
        else None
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
    has_department_column = seiyu_layout and has_seiyu_department_column(
        [item.label for item in items]
    )
    for item in items:
        if item.row in merged_labels:
            lines[merged_labels[item.row]] = ""
        label = item.label
        if has_department_column:
            label = SEIYU_DEPARTMENT_PREFIX.sub("", unicodedata.normalize("NFKC", label).strip())
        lines[item.row] = f"{label} ¥{item.amount}"
    return lines


def has_seiyu_department_column(labels: list[str]) -> bool:
    return sum(
        SEIYU_DEPARTMENT_PREFIX.match(unicodedata.normalize("NFKC", label).strip()) is not None
        for label in labels
    ) >= max(3, len(labels) * 0.75)


def parse_lines(lines: list[str], *, item_rows: list[int] | None = None) -> ReceiptData:
    """Conservative draft parser. Never invent adjustments to reconcile totals."""
    # Common glyph variants in Japanese model output (not a money correction).
    variants = str.maketrans("內稅值", "内税値")
    source_rows = [index for index, line in enumerate(lines) if line.strip()]
    normalized = [
        unicodedata.normalize("NFKC", lines[index]).translate(variants).strip()
        for index in source_rows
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
    for source_row, line in zip(source_rows, normalized, strict=True):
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
        if is_subtotal_line(line):
            seen_subtotal = True
            continue
        # A tax-letter suffix can be recognized in the same OCR box as
        # the whole product line. An explicit yen marker identifies the amount.
        flagged = FLAGGED_ITEM_LINE.fullmatch(line)
        match = flagged or amount_pattern.match(TAX_INCLUDED_PRICE.sub(r"\1", line))
        if match:
            name, raw = match.groups()
            if flagged and any(text.casefold() in {"seiyu", "西友"} for text in header):
                name = re.sub(r"^※\s*[0-9]{2}\s*", "", name)
            digits = raw.removeprefix("-").replace(",", "").lstrip("0") or "0"
            if len(digits) > len(str(MAX_JPY)) or int(digits) > MAX_JPY:
                continue
            amount = (-1 if raw.startswith("-") else 1) * int(digits)
            compact = "".join(name.split())
            if is_summary_label(name):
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
                if item_rows is not None:
                    item_rows.append(source_row)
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
