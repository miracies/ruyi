from __future__ import annotations

import json
import argparse
from copy import copy
from pathlib import Path

import openpyxl


BASE_DIR = Path(__file__).resolve().parents[1]
WORKBOOK_PATH = BASE_DIR / "host_prod.xlsx"
PAYLOAD_PATH = BASE_DIR / "host_prod_rows.json"
INCOMPATIBLE_RESULT = "检查结果：不符合兼容性规范"


def main() -> None:
    parser = argparse.ArgumentParser(description="Apply host compatibility hyperlinks and result styling.")
    parser.add_argument("--workbook", default=str(WORKBOOK_PATH))
    parser.add_argument("--payload", default=str(PAYLOAD_PATH))
    args = parser.parse_args()

    workbook_path = Path(args.workbook)
    payload_path = Path(args.payload)

    payload = json.loads(payload_path.read_text(encoding="utf-8"))
    wb = openpyxl.load_workbook(workbook_path)
    ws = wb["Sheet1"]

    applied = 0
    for link in payload.get("hyperlinks", []):
        row = int(link["row"])
        col = int(link["col"])
        url = str(link["url"]).strip()
        if not url:
            continue
        cell = ws.cell(row=row, column=col)
        cell.hyperlink = url
        font = copy(cell.font)
        font.color = "C00000" if INCOMPATIBLE_RESULT in str(cell.value or "") else "0563C1"
        font.underline = "single"
        cell.font = font
        applied += 1

    red_applied = 0
    for row in ws.iter_rows(min_col=6, max_col=6):
        cell = row[0]
        if INCOMPATIBLE_RESULT not in str(cell.value or ""):
            continue
        font = copy(cell.font)
        font.color = "C00000"
        cell.font = font
        red_applied += 1

    wb.save(workbook_path)
    print(
        json.dumps(
            {"workbook": str(workbook_path), "hyperlinks_applied": applied, "incompatible_red_cells": red_applied},
            ensure_ascii=False,
            indent=2,
        )
    )


if __name__ == "__main__":
    main()
