#!/usr/bin/env python3
"""Conservative target-release checks using the existing Compatibility Guide client."""

from __future__ import annotations

import argparse
import html
import json
import re
import sys
import urllib.error
import urllib.request
from pathlib import Path

from readiness import HCL, PASS, UNKNOWN, safe_dict, safe_list, text

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "compatibility_check" / "scripts"))
import build_host_prod as existing  # noqa: E402


class LiveHclClient(existing.BroadcomHclClient):
    """Reuse existing query methods without trusting persistent, undated cache."""

    def __init__(self, timeout: float = 10):
        self.cache = {"post": {}, "io_details": {}, "server": {}}
        self.timeout = timeout

    def post(self, path: str, body: dict | None = None) -> dict:
        key = json.dumps({"path": path, "body": body or {}}, sort_keys=True)
        if key in self.cache["post"]:
            return self.cache["post"][key]
        request = urllib.request.Request(
            f"{existing.BROADCOM_BASE}{path}",
            data=json.dumps(body or {}).encode("utf-8"),
            headers={"Accept": "application/json", "Content-Type": "application/json",
                     "Origin": existing.BROADCOM_BASE, "Referer": existing.BROADCOM_BASE + "/search?persona=live",
                     "USER-PERSONA": "live", "User-Agent": "Mozilla/5.0"}, method="POST")
        with urllib.request.urlopen(request, timeout=self.timeout) as response:
            payload = json.loads(response.read().decode("utf-8"))
        if not isinstance(payload, dict):
            raise ValueError("Unexpected Compatibility Guide response")
        self.cache["post"][key] = payload
        return payload


def result(rule: str, obj: str, status: str, observed: str, expected: str, advice: str, source: str = HCL) -> dict:
    return {"id": rule, "category": "硬件兼容", "object": obj, "profile": "共同", "status": status,
            "observed": observed, "expected": expected, "recommendation": advice, "source": source}


def normalize(value: object) -> str:
    return " ".join(text(value).strip().casefold().split())


def fields(response: dict) -> list:
    if response.get("success") is False:
        raise ValueError("Compatibility Guide returned an error")
    data = response.get("data")
    if not isinstance(data, dict) or not isinstance(data.get("fieldValues"), list):
        raise ValueError("Missing Compatibility Guide result fields")
    return data["fieldValues"]


def detail_values(payload: object, key: str) -> list:
    values = []
    if isinstance(payload, dict):
        if normalize(payload.get("displayKey")) == key and isinstance(payload.get("fieldValues"), list):
            values.extend(payload["fieldValues"])
        for value in payload.values():
            values.extend(detail_values(value, key))
    elif isinstance(payload, list):
        for value in payload:
            values.extend(detail_values(value, key))
    return values


def has_text(value: object) -> bool:
    if value is None:
        return False
    return bool(html.unescape(re.sub(r"<[^>]*>", "", text(value))).strip())


def cert_has_conditions(cert: dict) -> bool:
    if any(has_text(cert.get(key)) for key in ("alert", "notes", "additionalFirmwareVersion")):
        return True
    for entry in safe_list(cert.get("restricted")):
        if isinstance(entry, dict) and (has_text(entry.get("name")) or has_text(entry.get("url"))):
            return True
        if not isinstance(entry, dict) and has_text(entry):
            return True
    return False


def assess(inventory: dict, target: str, client=None, offline: bool = False) -> list[dict]:
    release = "ESXi 9.1" if target.startswith(("9.1.0", "9.1.1")) else ""
    client = client or LiveHclClient()
    outcomes = []
    hosts = safe_list(inventory.get("hosts"))
    unavailable = offline
    if not hosts:
        return [result("HCL-INVENTORY", "硬件清单", UNKNOWN, "未采集主机", "目标 ESX 硬件兼容性", "补充主机硬件清单。")]
    if not release:
        return [result("HCL-TARGET", "目标 ESX", UNKNOWN, target, "目标版本必须映射到 Broadcom 列出的发行版",
                       "确认目标版本后重新检查。")]
    for item in hosts:
        host = safe_dict(item)
        name = text(host.get("name")) or "主机"
        hw = safe_dict(host.get("hardware"))
        model, vendor, cpu = (text(hw.get(k)).strip() for k in ("model", "vendor", "cpu"))
        search = existing.server_search_url(model, release, "") if model else HCL
        observed = f"当前 ESXi={text(host.get('version'))} build {text(host.get('build'))}; 目标 HCL={release}; 型号={model}; CPU={cpu}"
        advice = "核对厂商、服务器型号、CPU 系列、BIOS 及目标补丁的官方认证。"
        if unavailable or not (model and vendor and cpu):
            outcomes.append(result("HCL-SERVER", name, UNKNOWN, observed + ("；HCL 未连接" if unavailable else "；硬件字段缺失"),
                                   f"服务器认证 {release}", advice, search))
        else:
            try:
                response = client.view_results("server", [{"displayKey": "productReleaseVersion", "filterValues": [release]}],
                                               keyword=[model], limit=100, sort_by="partnerName")
                matches = []
                for candidate in fields(response):
                    candidate = safe_dict(candidate)
                    names = [text(m.get("name")) if isinstance(m, dict) else text(m) for m in safe_list(candidate.get("model"))]
                    if any(normalize(n) == normalize(model) for n in names):
                        matches.append(candidate)
                if len(matches) == 1 and matches[0].get("uuid"):
                    search = existing.detail_url("server", matches[0]["uuid"])
                    observed += "; HCL 找到一个精确型号候选"
                else:
                    observed += f"; HCL 精确型号候选数={len(matches)}"
                # A model match alone does not prove CPU and BIOS certification.
                outcomes.append(result("HCL-SERVER", name, UNKNOWN, observed, f"服务器认证 {release}", advice, search))
            except (OSError, ValueError, KeyError, TypeError, urllib.error.URLError):
                unavailable = True
                outcomes.append(result("HCL-SERVER", name, UNKNOWN, observed + "; HCL 查询失败",
                                       f"服务器认证 {release}", "检查网络后重试，或通过链接人工查询。", search))

        components = safe_list(hw.get("components"))
        if not components:
            outcomes.append(result("HCL-IO", name, UNKNOWN, "未采集到网卡或存储控制器清单",
                                   f"I/O 设备认证 {release}", "检查读取权限，补充 PCI ID、驱动和固件。"))
        for component in components:
            component = safe_dict(component)
            device = text(component.get("name")) or "I/O 设备"
            obj = f"{name}/{device}"
            ids = [text(component.get(key)).strip().lower().removeprefix("0x").zfill(4) if component.get(key) else ""
                   for key in ("vid", "did", "svid", "ssid")]
            driver, driver_version, firmware = [text(component.get(key)).strip()
                                                 for key in ("driver", "driver_version", "firmware")]
            link = existing.io_search_url(*ids, release) if all(ids) else HCL
            observed = (f"目标={release}; PCI={':'.join(ids)}; 驱动={driver} {driver_version}; 固件={firmware}")
            advice = "核对目标 ESX 发行版的设备、驱动及固件认证组合；目标镜像中的驱动还需核对。"
            if unavailable or not all(ids + [driver, driver_version, firmware]):
                outcomes.append(result("HCL-IO", obj, UNKNOWN, observed + ("; HCL 未连接" if unavailable else "; 信息不完整"),
                                       "四项 PCI ID 和确切驱动/固件认证组合", advice, link))
                continue
            try:
                filters = [{"displayKey": key, "filterValues": [value]} for key, value in
                           zip(("productReleaseVersion", "vid", "did", "svid", "maxSsid"), [release] + ids)]
                matches = fields(client.view_results("io", filters, limit=100))
                if len(matches) != 1 or not safe_dict(matches[0]).get("uuid"):
                    outcomes.append(result("HCL-IO", obj, UNKNOWN, observed + f"; 候选设备数={len(matches)}",
                                           "唯一认证设备和确切版本组合", advice, link))
                    continue
                product_id = matches[0]["uuid"]
                link = existing.io_detail_url(product_id, *ids, release)
                details = client.view_details("io", product_id)
                if details.get("success") is False:
                    raise ValueError("Compatibility Guide details returned an error")
                # Re-check the identifiers in the authoritative detail, rather
                # than trusting that a changing remote API applied every filter.
                verified_ids = []
                for key in ("vid", "did", "svid", "ssid"):
                    values = {normalize(v).removeprefix("0x").zfill(4) for v in detail_values(details, key) if text(v).strip()}
                    verified_ids.append(values)
                ids_exact = all(values == {expected} for values, expected in zip(verified_ids, ids))
                model_notes = any(has_text(v) for v in detail_values(details, "notes"))
                certs = existing.find_cert_rows(details)
                exact = [c for c in certs if normalize(c.get("release")) == normalize(release)
                         and normalize(c.get("driverName")) == normalize(driver)
                         and normalize(c.get("driverVersion")) == normalize(driver_version)
                         and normalize(c.get("firmwareVersion")) == normalize(firmware)]
                unconditional = [c for c in exact if not cert_has_conditions(c)]
                status = PASS if ids_exact and unconditional and not model_notes else UNKNOWN
                if not ids_exact:
                    detail_message = "; 详情中的 PCI ID 不完整或不唯一"
                elif exact and (not unconditional or model_notes):
                    detail_message = "; 匹配记录含说明或限制，需人工复核"
                else:
                    detail_message = "; 精确认证组合已匹配" if exact else "; 未找到精确认证组合"
                outcomes.append(result("HCL-IO", obj, status,
                                       observed + detail_message,
                                       "四项 PCI ID 和确切驱动/固件认证组合", advice, link))
            except (OSError, ValueError, KeyError, TypeError, urllib.error.URLError):
                unavailable = True
                outcomes.append(result("HCL-IO", obj, UNKNOWN, observed + "; HCL 查询失败",
                                       "目标版本认证组合", "检查网络后重试或人工查询。", link))
        outcomes.append(result("HCL-PATCH-VSAN", name, UNKNOWN,
                               f"Compatibility Guide 发行版标签 {release}; 目标 VCF {target}",
                               "精确目标补丁、vSAN 存储设备及厂商附加组件均受支持",
                               "用目标映像、vSAN HCL 和 OEM 文档复核。"))
    return outcomes


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--inventory", required=True)
    parser.add_argument("--target", required=True)
    parser.add_argument("--output", required=True)
    parser.add_argument("--offline", action="store_true")
    args = parser.parse_args()
    inventory = json.loads(Path(args.inventory).read_text(encoding="utf-8-sig"))
    results = assess(inventory, args.target, offline=args.offline)
    output = Path(args.output)
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(results, ensure_ascii=False, indent=2), encoding="utf-8")


if __name__ == "__main__":
    main()
