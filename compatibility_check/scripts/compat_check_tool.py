from __future__ import annotations

import argparse
import csv
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import openpyxl
from openpyxl.styles import Font, PatternFill

import build_host_prod


BASE_DIR = Path(__file__).resolve().parents[1]
DEFAULT_CACHE = BASE_DIR / "broadcom_hcl_cache.json"
DEFAULT_NODE = Path(r"C:\Users\mirac\.cache\codex-runtimes\codex-primary-runtime\dependencies\node\bin\node.exe")
STANDARD_HEADERS = [
    "host_name",
    "cluster",
    "server_model",
    "cpu_model",
    "esxi_version",
    "bios_version",
    "component_name",
    "device_type",
    "vid",
    "did",
    "svid",
    "ssid",
    "firmware_version",
    "driver_name",
    "driver_version",
]


def norm_header(value) -> str:
    return str(value or "").strip()


def read_table(path: Path) -> list[dict]:
    if path.suffix.lower() == ".csv":
        with path.open("r", encoding="utf-8-sig", newline="") as handle:
            return [{norm_header(k): v for k, v in row.items()} for row in csv.DictReader(handle)]

    wb = openpyxl.load_workbook(path, read_only=True, data_only=True)
    ws = wb.active
    rows = ws.iter_rows(values_only=True)
    headers = [norm_header(h) for h in next(rows)]
    records = []
    for values in rows:
        if not any(values):
            continue
        records.append(dict(zip(headers, values)))
    wb.close()
    return records


def standard_device_fields(device_type: str) -> tuple[str, str]:
    value = build_host_prod.norm_text(device_type).lower()
    if value in {"vmnic", "nic", "network", "ethernet"} or "ethernet" in value or "network" in value:
        return "vmnic", "Ethernet controller"
    if "fc" in value or "fibre" in value or "fiber" in value:
        return "vmhba", "Fibre Channel"
    if "raid" in value:
        return "raid", "RAID bus controller"
    if "sas" in value or "hba" in value or "scsi" in value:
        return "vmhba", "Serial Attached SCSI controller"
    return build_host_prod.norm_text(device_type), build_host_prod.norm_text(device_type)


def standard_to_vivo_records(rows: list[dict]) -> list[dict]:
    records = []
    for row in rows:
        name = build_host_prod.norm_text(row.get("host_name"))
        cluster = build_host_prod.norm_text(row.get("cluster"))
        if not name or not cluster:
            continue

        vid = build_host_prod.norm_text(row.get("vid")).lower()
        did = build_host_prod.norm_text(row.get("did")).lower()
        svid = build_host_prod.norm_text(row.get("svid")).lower()
        ssid = build_host_prod.norm_text(row.get("ssid")).lower()
        device_type, device_class = standard_device_fields(row.get("device_type"))
        records.append(
            {
                "Name": name,
                "Cluster": cluster,
                "Memory Total (GB)": "",
                "Platform": build_host_prod.norm_text(row.get("server_model")),
                "BIOS-Version": build_host_prod.norm_text(row.get("bios_version")),
                "CPU Type": build_host_prod.norm_text(row.get("cpu_model")),
                "Version": build_host_prod.norm_text(row.get("esxi_version")),
                "Device Type": device_type,
                "Device": "",
                "Device Name": build_host_prod.norm_text(row.get("component_name")),
                "Device Class": device_class,
                "vmkchdev Line": "",
                "PCI ID (vmkchdev)": "",
                "VID:DID": f"{vid}:{did}" if vid and did else "",
                "SVID:SSID": f"{svid}:{ssid}" if svid and ssid else "",
                "ID Source": "standard",
                "Nic In Use": "",
                "Link Status": "",
                "vSwitch": "",
                "Driver": build_host_prod.norm_text(row.get("driver_name")),
                "Driver Version": build_host_prod.norm_text(row.get("driver_version")),
                "Firmware Version": build_host_prod.norm_text(row.get("firmware_version")),
                "HCL URL": "",
                "VID": vid,
                "DID": did,
                "SVID": svid,
                "SSID": ssid,
                "Slot Description": "",
                "Vendor Name": "",
            }
        )
    return records


def write_template(path: Path) -> None:
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Sheet1"
    ws.append(STANDARD_HEADERS)
    ws.append(
        [
            "10.0.0.1",
            "Cluster-A",
            "HP ProLiant DL380 Gen9",
            "Intel(R) Xeon(R) CPU E5-2680 v4",
            "7.0.3-24585291",
            "P89",
            "HP Smart Array P440ar controller",
            "raid",
            "103c",
            "3239",
            "103c",
            "21c0",
            "7.00",
            "nhpsa",
            "70.0051.0.100-4vmw",
        ]
    )
    header_fill = PatternFill("solid", fgColor="459B36")
    for cell in ws[1]:
        cell.fill = header_fill
        cell.font = Font(bold=True, color="FFFFFF")
    widths = [18, 20, 28, 34, 18, 16, 36, 16, 12, 12, 12, 12, 18, 18, 28]
    for index, width in enumerate(widths, start=1):
        ws.column_dimensions[openpyxl.utils.get_column_letter(index)].width = width
    path.parent.mkdir(parents=True, exist_ok=True)
    wb.save(path)


def resolve_node(explicit: str | None) -> str:
    if explicit:
        return explicit
    env_node = os.environ.get("COMPAT_CHECK_NODE")
    if env_node:
        return env_node
    if DEFAULT_NODE.exists():
        return str(DEFAULT_NODE)
    found = shutil.which("node")
    if found:
        return found
    raise SystemExit("Node.js was not found. Pass --node or set COMPAT_CHECK_NODE.")


def run_report_writer(payload_path: Path, output_path: Path, node: str) -> None:
    subprocess.run(
        [
            node,
            str(BASE_DIR / "scripts" / "write_host_prod.mjs"),
            "--payload",
            str(payload_path),
            "--output",
            str(output_path),
        ],
        cwd=str(BASE_DIR),
        check=True,
    )
    subprocess.run(
        [
            sys.executable,
            str(BASE_DIR / "scripts" / "apply_host_prod_links.py"),
            "--payload",
            str(payload_path),
            "--workbook",
            str(output_path),
        ],
        cwd=str(BASE_DIR),
        check=True,
    )


def load_input(path: Path, input_format: str) -> list[dict]:
    if input_format == "vivo-io-inspection":
        return build_host_prod.load_records(path)
    if input_format == "standard":
        return standard_to_vivo_records(read_table(path))
    raise ValueError(f"Unsupported input format: {input_format}")


def main() -> None:
    parser = argparse.ArgumentParser(description="Batch BIOS, firmware, and driver compatibility checker.")
    parser.add_argument("--input", help="Input .xlsx/.csv path.")
    parser.add_argument("--input-format", choices=["vivo-io-inspection", "standard"], default="vivo-io-inspection")
    parser.add_argument("--output", help="Output .xlsx path.")
    parser.add_argument("--cache", default=str(DEFAULT_CACHE), help="Broadcom HCL cache JSON path.")
    parser.add_argument("--payload-output", help="Optional JSON payload output path.")
    parser.add_argument("--node", help="Node.js executable used by the workbook writer.")
    parser.add_argument("--write-template", help="Write a standard input template and exit.")
    args = parser.parse_args()

    if args.write_template:
        write_template(Path(args.write_template))
        print(json.dumps({"template": args.write_template}, ensure_ascii=False, indent=2))
        return

    if not args.input or not args.output:
        parser.error("--input and --output are required unless --write-template is used.")

    input_path = Path(args.input)
    output_path = Path(args.output)
    payload_path = Path(args.payload_output) if args.payload_output else output_path.with_suffix(".json")
    cache_path = Path(args.cache)

    records = load_input(input_path, args.input_format)
    payload = build_host_prod.build_rows(records, cache_path=cache_path)
    payload_path.parent.mkdir(parents=True, exist_ok=True)
    payload_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")

    output_path.parent.mkdir(parents=True, exist_ok=True)
    run_report_writer(payload_path, output_path, resolve_node(args.node))
    print(
        json.dumps(
            {
                "input": str(input_path),
                "input_format": args.input_format,
                "output": str(output_path),
                "payload": str(payload_path),
                "cache": str(cache_path),
                "validation": payload["validation"],
            },
            ensure_ascii=False,
            indent=2,
        )
    )


if __name__ == "__main__":
    main()
