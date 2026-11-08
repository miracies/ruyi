#!/usr/bin/env python3
"""Render the readiness JSON as a portable, formula-safe Excel workbook."""

from __future__ import annotations

import argparse
import json
import math
import unicodedata
from pathlib import Path
from urllib.parse import urlsplit

from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter


COLUMNS = [
    ("规则ID", "id", 19), ("类别", "category", 16), ("对象", "object", 30),
    ("部署模式", "profile", 15), ("单项状态", "status", 13), ("实际值", "observed", 42),
    ("要求", "expected", 50), ("建议", "recommendation", 52), ("依据", "source", 38),
]
COLORS = {"通过": "D9EAD3", "不通过": "F4CCCC", "警告": "FFF2CC",
          "待确认": "D9EAF7", "不适用": "E7E6E6"}


def literal(value: object) -> str:
    if value is None:
        return ""
    if isinstance(value, (dict, list)):
        value = json.dumps(value, ensure_ascii=False, sort_keys=True)
    value = str(value)
    # Remove characters forbidden by the XLSX XML format and prevent formulas,
    # including whitespace-prefixed payloads commonly used in CSV exports.
    value = "".join(ch for ch in value if ch in "\t\n\r" or ord(ch) >= 32)
    if value.startswith(("\t", "\r")) or value.lstrip().startswith(("=", "+", "-", "@")):
        value = "'" + value
    return value[:32767]


def safe_url(value: object) -> str | None:
    if not isinstance(value, str) or any(ch in value for ch in "\r\n\t"):
        return None
    try:
        parsed = urlsplit(value)
        if parsed.scheme.lower() in {"https", "http"} and parsed.hostname and not parsed.username and not parsed.password:
            return value
    except ValueError:
        pass
    return None


def header(sheet, labels: list[str]) -> None:
    sheet.append(labels)
    for cell in sheet[1]:
        cell.font = Font(name="Microsoft YaHei", bold=True, color="FFFFFF")
        cell.fill = PatternFill("solid", fgColor="1F4E78")
        cell.alignment = Alignment(vertical="center", wrap_text=True)
    sheet.row_dimensions[1].height = 25
    sheet.freeze_panes = "A2"


def readable_row_height(values: list[object], widths: list[int]) -> float:
    """Allow wrapped Chinese and Latin guidance to be readable on opening."""
    lines = 1
    for value, width in zip(values, widths):
        paragraphs = str(value or "").splitlines() or [""]
        cell_lines = 0
        for paragraph in paragraphs:
            units = sum(2 if unicodedata.east_asian_width(ch) in {"W", "F"} else 1 for ch in paragraph)
            cell_lines += max(1, math.ceil(units / max(1, width - 4)))
        lines = max(lines, cell_lines)
    return min(170, max(20, lines * 17))


def write_workbook(report: dict, output: Path) -> None:
    wb = Workbook()
    overview = wb.active
    overview.title = "检查汇总"
    header(overview, ["项目", "内容"])
    for section in (report.get("metadata", {}), report.get("summary", {})):
        if isinstance(section, dict):
            for key, value in section.items():
                overview.append([literal(key), literal(value)])
    overview.column_dimensions["A"].width = 23
    overview.column_dimensions["B"].width = 110
    overview.auto_filter.ref = overview.dimensions
    for row in overview.iter_rows(min_row=2):
        for cell in row:
            cell.alignment = Alignment(vertical="top", wrap_text=True)
        overview.row_dimensions[row[0].row].height = readable_row_height([cell.value for cell in row], [23, 110])

    detail = wb.create_sheet("检查明细")
    header(detail, [item[0] for item in COLUMNS])
    for i, (_, _, width) in enumerate(COLUMNS, 1):
        detail.column_dimensions[get_column_letter(i)].width = width
    rows = report.get("results", [])
    if not isinstance(rows, list):
        raise ValueError("report.results must be an array")
    for result in rows:
        if not isinstance(result, dict):
            raise ValueError("each result must be an object")
        detail.append([literal(result.get(key)) for _, key, _ in COLUMNS])
        for cell in detail[detail.max_row]:
            cell.alignment = Alignment(vertical="top", wrap_text=True)
        status = detail.cell(detail.max_row, 5)
        status.fill = PatternFill("solid", fgColor=COLORS.get(result.get("status"), "FFFFFF"))
        url = safe_url(result.get("source"))
        if url:
            link = detail.cell(detail.max_row, 9)
            link.value = "查看依据"
            link.hyperlink = url
            link.font = Font(name="Microsoft YaHei", color="0563C1", underline="single")
        row = detail[detail.max_row]
        detail.row_dimensions[detail.max_row].height = readable_row_height(
            [cell.value for cell in row], [item[2] for item in COLUMNS])
    detail.auto_filter.ref = detail.dimensions
    output.parent.mkdir(parents=True, exist_ok=True)
    wb.save(output)


def main() -> None:
    parser = argparse.ArgumentParser(description="Write the VCF readiness XLSX report.")
    parser.add_argument("--input", required=True)
    parser.add_argument("--output", required=True)
    args = parser.parse_args()
    report = json.loads(Path(args.input).read_text(encoding="utf-8-sig"))
    if not isinstance(report, dict):
        raise ValueError("report must be an object")
    write_workbook(report, Path(args.output))


if __name__ == "__main__":
    main()
