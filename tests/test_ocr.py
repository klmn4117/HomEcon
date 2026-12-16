import asyncio
import subprocess
from datetime import date
from pathlib import Path

import pytest

from backend.ocr import PaddleProvider, PriceGlyphs, apply_price_column, group_lines, parse_lines


def test_receipt_parser_never_double_counts_tax_or_payment():
    result = parse_lines(
        [
            "スーパー",
            "2026年11月30日",
            "牛乳 ¥300",
            "値引 -50",
            "小計 250",
            "内消費税 18",
            "合計 ¥250",
            "現金 1000",
            "お釣り 750",
        ]
    )
    assert result.store == "スーパー" and result.date == date(2026, 11, 30)
    assert result.total_jpy == 250
    assert [(i.name, i.amount_jpy, i.kind) for i in result.items] == [
        ("牛乳", 300, "product"),
        ("値引", -50, "adjustment"),
    ]


def test_parser_leaves_unmatched_total_and_invalid_date_for_review():
    result = parse_lines(["スーパー", "2026/02/30", "パン 100", "合計 110"])
    assert result.date is None
    assert result.total_jpy == 110 and sum(i.amount_jpy for i in result.items) == 100


def test_tax_glyph_variant_is_not_a_product():
    result = parse_lines(["スーパー", "牛乳 300", "內消費稅 18", "合計 300"])
    assert len(result.items) == 1 and result.items[0].name == "牛乳"


def test_boxes_group_price_with_product_and_sort_rows():
    lines = group_lines(
        ["250", "牛乳", "スーパー", "合計", "250"],
        [[100, 31, 130, 51], [0, 30, 50, 50], [0, 0, 100, 20], [0, 60, 50, 80], [100, 60, 130, 80]],
    )
    assert lines == ["スーパー", "牛乳 250", "合計 250"]


def test_receipt_identifiers_and_out_of_range_numbers_are_not_amounts():
    result = parse_lines(
        [
            "Market",
            "# 03 51392",
            "取引ID 1234567890123456",
            "番号候補 1234567890123456",
            "パン 100",
            "合計 1234567890123456",
            "合計 100",
        ]
    )

    assert result.total_jpy == 100
    assert [(item.name, item.amount_jpy) for item in result.items] == [("パン", 100)]


def test_dining_uses_total_with_independent_payment_corroboration():
    receipt = parse_lines(
        [
            "鉄板焼きダイニング",
            "みやじま亭",
            "2026/12/12 21:47",
            "2名様",
            "山芋鉄板 ￥880",
            "合計 ￥5.753",
            "クレジット ￥5,753",
        ]
    )
    assert receipt.store == "みやじま亭"
    assert receipt.total_jpy == 5753
    assert [(item.name, item.amount_jpy) for item in receipt.items] == [("外食", 5753)]


def test_uncertain_dining_total_does_not_replace_items():
    receipt = parse_lines(["居酒屋", "2026/12/12", "枝豆 ¥300", "合計 ¥5.753", "クレジット ¥5,735"])
    assert receipt.total_jpy is None
    assert [(item.name, item.amount_jpy) for item in receipt.items] == [("枝豆", 300)]


def test_store_without_dining_evidence_preserves_items_and_recognizes_corroborated_total():
    receipt = parse_lines(["SEIYU", "2026年12月 3日", "牛乳 ¥250", "合十 ¥250", "PayPay ¥250"])
    assert receipt.date == date(2026, 12, 3)
    assert receipt.total_jpy == 250
    assert [(item.name, item.amount_jpy) for item in receipt.items] == [("牛乳", 250)]


def test_conflicting_total_labels_are_left_for_review():
    receipt = parse_lines(["レストラン", "2026/12/12", "料理 ¥500", "合計 ¥500", "税込合計 ¥550"])
    assert receipt.total_jpy is None
    assert [(item.name, item.amount_jpy) for item in receipt.items] == [("料理", 500)]


def test_guest_count_in_receipt_header_can_identify_dining():
    receipt = parse_lines(["店名", "2026/12/12", "伝票番号 123 2名様", "料理 ¥600", "合計 ¥600"])
    assert [(item.name, item.amount_jpy) for item in receipt.items] == [("外食", 600)]


def test_guest_count_in_product_name_does_not_make_receipt_dining():
    receipt = parse_lines(["売店", "2026/12/12", "2名様セット ¥600", "合計 ¥600"])
    assert [(item.name, item.amount_jpy) for item in receipt.items] == [("2名様セット", 600)]


def test_price_column_trims_only_outside_the_aligned_digits_when_subtotal_matches():
    texts, boxes, glyphs = ["西友"], [[5, 0, 90, 18]], [None]
    for row, (label, value, beyond_column) in enumerate(
        [
            ("品目A", "¥159C", True),
            ("品目B", "¥1990", True),
            ("品目C", "¥107イ", True),
            ("品目D", "¥350", False),
            ("品目E", "¥990", True),
            ("小計 5点", "¥914", False),
            ("合計", "¥985", False),
        ],
        start=1,
    ):
        y = row * 30
        right = 210 if beyond_column else 200
        edges = tuple((x - 7, x) for x in range(right - 10 * (len(value) - 1), right + 1, 10))
        texts.extend((label, value))
        boxes.extend(([5, y, 85, y + 18], [right - len(value) * 10, y, right, y + 18]))
        glyphs.extend((None, PriceGlyphs(y + 9, edges)))

    result = parse_lines(group_lines(texts, boxes, glyphs))
    assert result.total_jpy == 985
    assert [item.amount_jpy for item in result.items] == [159, 199, 107, 350, 99]

    no_geometry = parse_lines(group_lines(texts, boxes))
    assert 1990 in [item.amount_jpy for item in no_geometry.items]
    texts[-3] = "¥915"
    wrong_subtotal = parse_lines(group_lines(texts, boxes, glyphs))
    assert 1990 in [item.amount_jpy for item in wrong_subtotal.items]


def test_coded_seiyu_layout_removes_department_codes_only_from_product_rows():
    rows = [
        [(5, 90, "SEIYU")],
        [(5, 100, "2名様")],
        [(5, 89, "49 ２倍巻トイレットロール"), (152, 200, "¥6V")],
        [(5, 95, "※92 濃口しょうゆ"), (142, 200, "¥159C")],
        [(5, 90, "94にんじん"), (150, 200, "¥99C")],
        [(5, 76, "小計 3点"), (150, 194, "¥264")],
        [(5, 76, "合計"), (148, 197, "¥285")],
    ]
    lines = apply_price_column(rows)
    assert lines[1] == "2名様"
    assert lines[2:5] == ["2倍巻トイレットロール ¥6", "濃口しょうゆ ¥159", "にんじん ¥99"]
    assert lines[-1] == "合計 ¥285"

    rows[0] = [(5, 90, "他の店舗")]
    assert apply_price_column(rows)[2].startswith("49 ２倍巻")


@pytest.mark.parametrize("settlement,expected", [("5,391", 5391), ("5,241", None)])
def test_tax_included_item_retains_model_number_and_split_payment_is_not_an_item(
    settlement, expected
):
    result = parse_lines([
        "ニトリ",
        "2026年12月13日 18:34",
        "テイハンパツマクラ プレミアF3 P220 ¥5,391内",
        "75507572",
        "10%対象 1点 ¥5,391",
        "(内税10%対象税額 ¥490)",
        "合計 ¥5.391",
        "ポイント利用 ¥150",
        "PayPay ¥5,241",
        f"決済合計 ¥{settlement}",
    ])
    assert result.total_jpy == expected
    assert [(item.name, item.amount_jpy) for item in result.items] == [
        ("テイハンパツマクラ プレミアF3 P220", 5391)
    ]


@pytest.mark.parametrize("has_first_pass", [True, False])
def test_ocr_subprocess_timeout_fails_even_with_first_pass(monkeypatch, has_first_pass):
    def timeout(command, **kwargs):
        if has_first_pass:
            Path(command[-1]).write_text('{"total_jpy":5753}', encoding="utf-8")
        raise subprocess.TimeoutExpired(command, kwargs["timeout"])

    monkeypatch.setattr(subprocess, "run", timeout)
    with pytest.raises(subprocess.TimeoutExpired):
        asyncio.run(PaddleProvider().extract(b"receipt"))


def test_prefers_explicit_store_to_advertising_and_accepts_quicpay_corroboration():
    result = parse_lines([
        "領収書",
        "激安の殿堂",
        "別の見出し",
        "Produced by",
        "本社：東京都",
        "様",
        "ピカソ国分寺店 TEL000-000-0000",
        "2026/06/16 20:52",
        "商品 350×6缶 ¥758",
        "小計 ¥758",
        "10%税額 ¥75",
        "合十 ¥833",
        "QUICPay支払 ¥833",
    ])
    assert result.store == "ピカソ国分寺店"
    assert result.total_jpy == 833
    assert [item.amount_jpy for item in result.items] == [758]


def test_simplified_total_label_keeps_product_and_discount_rows():
    result = parse_lines([
        "スーパー",
        "商品A 119※",
        "商品B 119※",
        "割引 30% -36",
        "商品C 119※",
        "割引 30% -36",
        "商品D 119※",
        "割引 30% -36",
        "小計 ¥368",
        "外税8% ¥29",
        "合计 ¥397",
        "QUICPay支払 ¥397",
    ])
    assert result.total_jpy == 397
    assert [item.amount_jpy for item in result.items if item.kind == "product"] == [119] * 4
    assert [item.amount_jpy for item in result.items if item.kind == "adjustment"] == [-36] * 3
