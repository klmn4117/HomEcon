"""Measure the receipt OCR provider against manually transcribed local fixtures."""

import argparse
import asyncio
import json
import statistics
import unicodedata
from collections import Counter
from datetime import date as Date
from pathlib import Path
from time import perf_counter

from pydantic import BaseModel, ConfigDict, TypeAdapter

from backend.ocr import PaddleProvider, ReceiptData
from backend.receipt_schemas import ItemInput


class ExpectedReceipt(ReceiptData):
    model_config = ConfigDict(extra="forbid")
    store: str | None
    date: Date | None
    total_jpy: int | None
    items: list[ItemInput]


class Sample(BaseModel):
    model_config = ConfigDict(extra="forbid")
    image: Path
    expected: ExpectedReceipt


def normalized_name(value: str) -> str:
    return "".join(unicodedata.normalize("NFKC", value).split()).casefold()


def items_by_key(receipt: ReceiptData) -> Counter:
    return Counter(
        (normalized_name(item.name), item.amount_jpy, item.kind) for item in receipt.items
    )


async def measure(samples: list[Sample], directory: Path, repeats: int) -> dict:
    provider = PaddleProvider()
    rows = []
    for index, sample in enumerate(samples, start=1):
        image = (directory / sample.image).read_bytes()
        expected = sample.expected
        wanted = items_by_key(expected)
        for run in range(1, repeats + 1):
            start = perf_counter()
            try:
                actual = await provider.extract(image)
            except Exception as exc:
                rows.append(
                    {
                        "sample": index,
                        "run": run,
                        "seconds": round(perf_counter() - start, 3),
                        "error": type(exc).__name__,
                    }
                )
                continue
            seconds = round(perf_counter() - start, 3)
            found = items_by_key(actual)
            rows.append(
                {
                    "sample": index,
                    "run": run,
                    "seconds": seconds,
                    "store_match": normalized_name(actual.store or "")
                    == normalized_name(expected.store or ""),
                    "date_match": actual.date == expected.date,
                    "total_match": actual.total_jpy == expected.total_jpy,
                    "items_matched": (found & wanted).total(),
                    "items_expected": wanted.total(),
                    "items_found": found.total(),
                    "item_sum_matches_total": (
                        actual.total_jpy is not None
                        and sum(item.amount_jpy for item in actual.items) == actual.total_jpy
                    ),
                }
            )
    completed = [row for row in rows if "error" not in row]
    times = [row["seconds"] for row in completed]
    return {
        "samples": len(samples),
        "successful_runs": len(completed),
        "failed_runs": len(rows) - len(completed),
        "median_seconds": statistics.median(times) if times else None,
        "max_seconds": max(times) if times else None,
        "runs": rows,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("manifest", type=Path)
    parser.add_argument("--repeats", type=int, choices=range(1, 6), default=1)
    args = parser.parse_args()
    try:
        schema = TypeAdapter(list[Sample])
        samples = schema.validate_json(args.manifest.read_bytes())
    except (OSError, ValueError):
        parser.exit(2, "Invalid manifest. Check the local file and expected field types.\n")
    if not samples:
        parser.error("The manifest must contain at least one sample.")
    try:
        result = asyncio.run(measure(samples, args.manifest.parent, args.repeats))
    except OSError:
        parser.exit(2, "Could not read an image. Check the paths relative to the manifest.\n")
    print(json.dumps(result, indent=2))
    if result["failed_runs"]:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
