"""Browser download artifacts for reports and transcript bundles."""

from __future__ import annotations

import html
import io
import zipfile
from typing import Iterable

import pandas as pd


EXPORT_COLUMNS = [
    "Channel", "Channel URL", "Subscribers", "Age (days)", "Total View",
    "Spike Ratio", "Has Shorts", "Last Upload", "Avg Length (min)", "View/Sub",
]


def export_frame(frame: pd.DataFrame) -> pd.DataFrame:
    if "Status" in frame.columns:
        frame = frame[frame["Status"].fillna("").eq("done")]
    available = [column for column in EXPORT_COLUMNS if column in frame.columns]
    result = frame.loc[:, available].copy()
    for column in result.columns:
        if result[column].dtype == object:
            result[column] = result[column].map(_safe_spreadsheet_value)
    return result


def _safe_spreadsheet_value(value):
    text = str(value)
    if text[:1] in {"=", "+", "-", "@"}:
        return "'" + text
    return value


def _safe_dataframe(frame: pd.DataFrame) -> pd.DataFrame:
    result = frame.copy()
    for column in result.columns:
        if result[column].dtype == object:
            result[column] = result[column].map(_safe_spreadsheet_value)
    return result


def csv_bytes(frame: pd.DataFrame) -> bytes:
    return export_frame(frame).to_csv(index=False, encoding="utf-8-sig").encode("utf-8-sig")


def xlsx_bytes(frame: pd.DataFrame) -> bytes:
    output = io.BytesIO()
    with pd.ExcelWriter(output, engine="openpyxl") as writer:
        export_frame(frame).to_excel(writer, index=False, sheet_name="Niche Analysis")
    return output.getvalue()


def dataframe_xlsx_bytes(frame: pd.DataFrame, sheet_name: str = "Results") -> bytes:
    """Create a spreadsheet from an already-shaped result table."""
    output = io.BytesIO()
    with pd.ExcelWriter(output, engine="openpyxl") as writer:
        _safe_dataframe(frame).to_excel(writer, index=False, sheet_name=sheet_name[:31])
    return output.getvalue()


def html_bytes(frame: pd.DataFrame) -> bytes:
    safe = export_frame(frame).copy()
    for column in safe.columns:
        safe[column] = safe[column].map(lambda value: html.escape(str(value)))
    document = """<!doctype html><html><head><meta charset="utf-8"><title>YouTube Niche Analysis</title>
    <style>body{font-family:Arial,sans-serif;margin:32px;background:#f4f6f9;color:#1f2937}table{border-collapse:collapse;width:100%;background:white}th,td{border:1px solid #d1d5db;padding:8px;text-align:left}th{background:#1f2937;color:white}</style>
    </head><body><h1>YouTube Niche Analysis Report</h1>""" + safe.to_html(index=False, escape=False) + "</body></html>"
    return document.encode("utf-8")


def transcript_zip(files: Iterable[tuple[str, bytes]]) -> bytes:
    output = io.BytesIO()
    with zipfile.ZipFile(output, "w", zipfile.ZIP_DEFLATED) as archive:
        for name, content in files:
            archive.writestr(name, content)
    return output.getvalue()
