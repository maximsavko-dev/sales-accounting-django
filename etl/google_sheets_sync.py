"""
Загрузка данных напрямую из Google Таблиц по ссылке (CSV export URL).
Поддерживает как обычную ссылку вида https://docs.google.com/spreadsheets/d/<ID>/edit#gid=<GID>,
так и прямую экспорт-ссылку.
"""

from __future__ import annotations

import re
import requests

from etl.cleaner import CleanReport, parse_csv_bytes


SHEET_ID_RE = re.compile(r"/spreadsheets/d/([a-zA-Z0-9_-]+)")
GID_RE = re.compile(r"[#&?]gid=(\d+)")


def build_google_sheets_csv_url(sheet_url: str) -> str:
    if "export?format=csv" in sheet_url:
        return sheet_url
    match = SHEET_ID_RE.search(sheet_url)
    if not match:
        raise ValueError("Некорректная ссылка на Google Таблицу (не найден ID таблицы).")
    sheet_id = match.group(1)
    gid_match = GID_RE.search(sheet_url)
    gid = gid_match.group(1) if gid_match else "0"
    return f"https://docs.google.com/spreadsheets/d/{sheet_id}/export?format=csv&gid={gid}"


def fetch_google_sheet(sheet_url: str, timeout: int = 20) -> CleanReport:
    csv_url = build_google_sheets_csv_url(sheet_url)
    response = requests.get(csv_url, timeout=timeout)
    response.raise_for_status()
    return parse_csv_bytes(response.content)
