import re
from datetime import date

from fastapi import HTTPException


def month_bounds(month: str) -> tuple[date, date]:
    if not re.fullmatch(r"\d{4}-(0[1-9]|1[0-2])", month):
        raise HTTPException(422, "月はYYYY-MM形式で指定してください")
    year, number = map(int, month.split("-"))
    if not 1 <= year <= 9998:
        raise HTTPException(422, "年は0001から9998で指定してください")
    return date(year, number, 1), date(year + (number == 12), number % 12 + 1, 1)


def previous_month(month: str) -> str | None:
    start, _ = month_bounds(month)
    if start.year == 1 and start.month == 1:
        return None
    return f"{start.year - (start.month == 1):04d}-{(start.month - 2) % 12 + 1:02d}"
