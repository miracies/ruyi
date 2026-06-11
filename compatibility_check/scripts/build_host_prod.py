from __future__ import annotations

import json
import re
import time
import urllib.error
import urllib.parse
import urllib.request
from collections import Counter, defaultdict
from pathlib import Path
from typing import Iterable

import openpyxl


BASE_DIR = Path(__file__).resolve().parents[1]
SOURCE_KEY = "221507"
OUTPUT_JSON = BASE_DIR / "host_prod_rows.json"
HCL_CACHE_JSON = BASE_DIR / "broadcom_hcl_cache.json"
BROADCOM_BASE = "https://compatibilityguide.broadcom.com"

HEADERS = ["集群名称", "服务器型号", "ESXi版本", "部件型号/硬件ID号", "当前固件驱动版本", "检查结果"]


def norm_text(value) -> str:
    return re.sub(r"\s+", " ", str(value or "").strip())


def natural_key(value: str):
    return [int(part) if part.isdigit() else part.lower() for part in re.split(r"(\d+)", value or "")]


def short_platform(platform: str) -> str:
    p = norm_text(platform)
    mapping = {
        "HPE ProLiant XL270d Gen10": "HPE XL270d Gen10",
        "HPE ProLiant DL380 Gen10": "HPE DL380 Gen10",
        "HPE ProLiant DL580 Gen10": "HPE DL580 Gen10",
        "HP ProLiant DL380 Gen9": "HP DL380 Gen9",
        "HP ProLiant DL580 Gen9": "HP DL580 Gen9",
        "Dell Inc. PowerEdge R740xd": "Dell R740xd",
        "Dell Inc. R740XD vSAN Ready Node": "Dell R740xd",
        "Dell Inc. PowerEdge R740": "Dell R740",
        "New H3C Technologies Co., Ltd. UniServer R4900 G3": "H3C R4900 G3",
        "H3C H3C UniServer R4900 G3": "H3C R4900 G3",
        "H3C R4900 G3": "H3C R4900 G3",
        "New H3C Technologies Co., Ltd. R5300 G5": "H3C R5300 G5",
        "H3C H3C UniServer R4900 G5": "H3C R4900 G5",
        "Nettrix R620 G30": "Nettrix R620 G30",
        "Inspur SA5280M6": "Inspur SA5280M6",
        "Suma X7450A0": "Suma X7450A0",
    }
    return mapping.get(p, p.replace("Dell Inc. PowerEdge", "Dell").strip())


def short_cpu(cpu: str) -> str:
    c = norm_text(cpu)
    intel = re.search(
        r"Intel\(R\) Xeon\(R\)\s+(?:CPU\s+)?(?:[A-Za-z]+\s+)?(Gold|Silver|Platinum|Bronze)\s+([0-9A-Za-z]+)",
        c,
        re.I,
    )
    if intel:
        return f"Intel {intel.group(1).title()} {intel.group(2)}"
    xeon_e = re.search(r"Intel\(R\) Xeon\(R\)\s+CPU\s+(E[0-9]-[0-9A-Za-z]+(?:\s+v\d+)?)", c, re.I)
    if xeon_e:
        return f"Intel {xeon_e.group(1)}"
    amd = re.search(r"AMD EPYC\s+([0-9A-Za-z]+)", c, re.I)
    if amd:
        return f"AMD EPYC {amd.group(1)}"
    return c


def esxi_compact(version: str, spaced: bool = False) -> str:
    v = norm_text(version)
    if v.startswith("7.0.3"):
        return "7.0 U3" if spaced else "7.0U3"
    if v.startswith("8.0.3"):
        return "8.0 U3" if spaced else "8.0U3"
    if v.startswith("8.0.2"):
        return "8.0 U2" if spaced else "8.0U2"
    if v.startswith("8.0.1"):
        return "8.0 U1" if spaced else "8.0U1"
    return v


def esxi_release(version: str) -> str:
    v = norm_text(version)
    if v.startswith("7.0.3") or v in {"7.0U3", "7.0 U3"}:
        return "ESXi 7.0 U3"
    if v.startswith("8.0.3") or v in {"8.0U3", "8.0 U3"}:
        return "ESXi 8.0 U3"
    if v.startswith("8.0.2") or v in {"8.0U2", "8.0 U2"}:
        return "ESXi 8.0 U2"
    if v.startswith("8.0.1") or v in {"8.0U1", "8.0 U1"}:
        return "ESXi 8.0 U1"
    if v.startswith("7.0.2") or v in {"7.0U2", "7.0 U2"}:
        return "ESXi 7.0 U2"
    if v.startswith("7.0.1") or v in {"7.0U1", "7.0 U1"}:
        return "ESXi 7.0 U1"
    if v.startswith("7.0"):
        return "ESXi 7.0"
    return f"ESXi {v}" if v and not v.startswith("ESXi ") else v


def clean_driver_version(version: str) -> str:
    v = norm_text(version)
    if not v:
        return ""
    markers = [".700.", ".701.", ".702.", ".703.", ".800."]
    cut = len(v)
    for marker in markers:
        pos = v.find(marker)
        if pos != -1:
            cut = min(cut, pos)
    return v[:cut].strip()


def normalize_version(value: str) -> str:
    v = norm_text(value).lower()
    v = re.sub(r"^(当前)?(固件|驱动)版本[:：]\s*", "", v)
    v = re.sub(r"\s+", "", v)
    return v.strip()


def version_parts(value: str) -> tuple:
    v = normalize_version(value)
    parts = [int(part) for part in re.findall(r"\d+", v)]
    while parts and parts[-1] == 0:
        parts.pop()
    return tuple(parts)


def version_ge(current: str, minimum: str) -> bool:
    if not current or not minimum:
        return False
    cur = version_parts(current)
    minv = version_parts(minimum)
    if not cur or not minv:
        return normalize_version(current) == normalize_version(minimum)
    width = max(len(cur), len(minv))
    return cur + (0,) * (width - len(cur)) >= minv + (0,) * (width - len(minv))


def same_or_newer(current: str, expected: str) -> bool:
    if not current or not expected:
        return False
    cur = normalize_version(current)
    exp = normalize_version(expected)
    if cur == exp or exp in cur:
        return True
    return version_ge(current, expected)


def parse_vid_did(value: str) -> tuple[str, str]:
    parts = norm_text(value).lower().split(":")
    if len(parts) == 2:
        return parts[0], parts[1]
    return "", ""


def io_search_url(vid: str, did: str, svid: str, ssid: str, release: str = "") -> str:
    params = [
        ("program", "io"),
        ("persona", "live"),
        ("column", ""),
        ("order", "asc"),
        ("vid", f"[{vid.lower()}]"),
        ("did", f"[{did.lower()}]"),
        ("svid", f"[{svid.lower()}]"),
        ("maxSsid", f"[{ssid.lower()}]"),
    ]
    if release:
        params.append(("productReleaseVersion", f"[{release}]"))
    params.extend([("activePage", "1"), ("activeDelta", "20")])
    return f"{BROADCOM_BASE}/search?" + "&".join(f"{key}={urllib.parse.quote_plus(value)}" for key, value in params)


def detail_url(program_id: str, product_id: str | int) -> str:
    return f"{BROADCOM_BASE}/search?persona=live&program={program_id}&productId={product_id}"


def server_detail_url(product_id: str | int, keyword: str, release: str, cpu_series: str, redirect_from: str) -> str:
    params = [
        ("program", "server"),
        ("productId", str(product_id)),
        ("persona", "live"),
        ("column", "partnerName"),
        ("order", "asc"),
        ("keyword", keyword),
        ("productReleaseVersion", f"[{release}]"),
    ]
    if cpu_series:
        params.append(("cpuSeries", f"[{cpu_series}]"))
    params.extend(
        [
            ("activePage", "1"),
            ("activeDelta", "20"),
            ("redirectFrom", redirect_from),
        ]
    )
    encoded = []
    for key, value in params:
        quote = urllib.parse.quote if key == "redirectFrom" else urllib.parse.quote_plus
        encoded.append(f"{key}={quote(value)}")
    return f"{BROADCOM_BASE}/detail?" + "&".join(encoded)


def server_search_url(keyword: str, release: str, cpu_series_value: str) -> str:
    params = [
        ("persona", "live"),
        ("program", "server"),
        ("column", "partnerName"),
        ("order", "asc"),
        ("keyword", keyword),
        ("productReleaseVersion", f"[{release}]"),
    ]
    if cpu_series_value:
        params.append(("cpuSeries", f"[{cpu_series_value}]"))
    params.extend([("activePage", "1"), ("activeDelta", "20")])
    return f"{BROADCOM_BASE}/search?" + "&".join(f"{key}={urllib.parse.quote_plus(value)}" for key, value in params)


def io_detail_url(product_id: str | int, vid: str, did: str, svid: str, ssid: str, release: str) -> str:
    params = [
        ("program", "io"),
        ("productId", str(product_id)),
        ("persona", "live"),
        ("column", "brandName"),
        ("order", "asc"),
        ("vid", f"[{vid.lower()}]"),
        ("did", f"[{did.lower()}]"),
        ("svid", f"[{svid.lower()}]"),
        ("maxSsid", f"[{ssid.lower()}]"),
        ("productReleaseVersion", f"[{release}]"),
        ("activePage", "1"),
        ("activeDelta", "20"),
        ("redirectFrom", release),
    ]
    encoded = []
    for key, value in params:
        quote = urllib.parse.quote if key == "redirectFrom" else urllib.parse.quote_plus
        encoded.append(f"{key}={quote(value)}")
    return f"{BROADCOM_BASE}/detail?" + "&".join(encoded)


def with_link(text: str, url: str) -> str:
    return text


def server_search_terms(raw_platform: str, platform: str) -> list[str]:
    raw = norm_text(raw_platform)
    short = norm_text(platform)
    terms = []
    compact = re.sub(r"^(HPE|HP|Dell|H3C|Inspur|Suma|Nettrix)\s+", "", short, flags=re.I)
    if compact and compact not in terms:
        terms.append(compact)
    for value in [raw, short]:
        if value and value not in terms:
            terms.append(value)
    patterns = [
        r"(ProLiant\s+\S+\s+Gen\d+\s*Plus)",
        r"(ProLiant\s+\S+\s+Gen\d+)",
        r"(PowerEdge\s+\S+)",
        r"(UniServer\s+\S+\s+G\d+)",
        r"(R\d+\s+G\d+)",
        r"(SA\d+M\d+)",
        r"(X\d+A\d+)",
    ]
    for pattern in patterns:
        match = re.search(pattern, raw, re.I)
        if match and match.group(1) not in terms:
            terms.append(match.group(1))
    return terms


def cpu_series(cpu: str) -> str:
    c = norm_text(cpu)
    intel_e = re.search(r"E([357])-([0-9])([0-9]{3})(?:\s*v(\d+))?", c, re.I)
    if intel_e:
        family = intel_e.group(1)
        first = intel_e.group(2)
        version = intel_e.group(4)
        if family == "5":
            base = f"Intel Xeon E5-{first}600"
        elif family == "7":
            base = "Intel Xeon E7-8800/4800/2800" if first == "2" else "Intel Xeon E7-8800/4800"
        else:
            base = f"Intel Xeon E3-{first}200"
        return f"{base}-v{version} Series" if version else f"{base} Series"

    gold = re.search(r"(?:Gold|Intel Gold)\s+([0-9]{4})", c, re.I)
    silver = re.search(r"(?:Silver|Intel Silver)\s+([0-9]{4})", c, re.I)
    platinum = re.search(r"(?:Platinum|Intel Platinum)\s+([0-9]{4})", c, re.I)
    bronze = re.search(r"(?:Bronze|Intel Bronze)\s+([0-9]{4})", c, re.I)
    model = gold or silver or platinum or bronze
    if model:
        number = model.group(1)
        prefix = int(number[:2])
        if number.startswith("81"):
            return "Intel Xeon Platinum 8100 (Skylake-SP) Series"
        if number.startswith("82"):
            return "Intel Xeon Platinum 8200 (Cascade-Lake-SP) Series"
        if number.startswith("83"):
            return "Intel Xeon Platinum 8300 (Ice-Lake-SP) Series"
        if number.startswith("84"):
            return "Intel Xeon Platinum 8400 (Sapphire-Rapids-SP) Series"
        if prefix in {61, 51, 41, 31}:
            return "Intel Xeon Gold 6100/5100, Silver 4100, Bronze 3100 (Skylake-SP) Series"
        if prefix in {62, 52, 42, 32}:
            return "Intel Xeon Gold 6200/5200 (Cascade-Lake-SP/Refresh) Series"
        if prefix in {63, 53, 43}:
            return "Intel Xeon Gold 6300/5300 (Ice-Lake-SP) Series"
        if prefix in {64, 54, 44, 34}:
            return "Intel Xeon Gold 6400/5400 (Sapphire-Rapids-SP) Series"
        if prefix in {65, 55, 45, 35}:
            return "Intel Xeon Gold 6500/5500 (Emerald Rapids-SP) Series"

    amd = re.search(r"AMD EPYC\s+([0-9]{4})", c, re.I)
    if amd:
        number = amd.group(1)
        if number.startswith("7"):
            if number[1] in {"0", "1"}:
                return "AMD EPYC 7001 Series"
            if number[1] == "2":
                return "AMD EPYC 7002/7Fx2/7Hx2 Series"
            if number[1] == "3":
                return "AMD EPYC 7003/7003X Series"
        if number.startswith("8"):
            return "AMD EPYC 8004 Series"
        if number.startswith("9"):
            return "AMD EPYC 9004 Series"
    return ""


def platform_tokens(platform: str) -> set[str]:
    return {token.lower() for token in re.findall(r"[A-Za-z]+\d+[A-Za-z]*|Gen\d+|G\d+|\d+[A-Za-z]+", platform or "")}


def model_matches(model: str, platform: str) -> bool:
    model_norm = norm_text(model).lower()
    tokens = platform_tokens(platform)
    return bool(tokens) and all(token.lower() in model_norm for token in tokens)


def partner_matches(partner: str, platform: str, raw_platform: str) -> bool:
    p = norm_text(partner).lower()
    hay = f"{platform} {raw_platform}".lower()
    if "hpe" in hay or "hewlett packard enterprise" in hay:
        return "hewlett packard enterprise" in p
    if re.search(r"\bhp\b", hay):
        return p == "hp" or "hewlett packard enterprise" in p
    if "dell" in hay:
        return "dell" in p
    if "h3c" in hay:
        return "h3c" in p
    if "inspur" in hay or "ieit" in hay:
        return "inspur" in p or "ieit" in p
    if "nettrix" in hay:
        return "nettrix" in p
    if "suma" in hay:
        return "suma" in p
    return True


def hardware_id(row: dict) -> str:
    left = norm_text(row.get("VID:DID"))
    right = norm_text(row.get("SVID:SSID"))
    return f"{left} {right}".strip()


def component_short_name(row: dict) -> str:
    name = norm_text(row.get("Device Name"))
    cls = norm_text(row.get("Device Class"))
    driver = norm_text(row.get("Driver"))
    hay = f"{name} {cls} {driver}".lower()

    if "qle2742" in hay:
        return "QLE2742"
    if "qle2692" in hay or "2600 series" in hay:
        return "QLE2692"
    if "lpe16000" in hay:
        return "Emulex LPe16000"
    if "lpe31000" in hay or "lpe32000" in hay:
        return "Emulex LPe32000"
    if "hba330" in hay:
        return "Dell HBA330"
    if "h730p" in hay:
        return "PERC H730P"
    if "h755" in hay:
        return "PERC H755"
    if "megaraid" in hay and "9560" in hay:
        return "MegaRAID 9560"
    if "megaraid" in hay:
        return "MegaRAID SAS"
    if "p408i-p" in hay:
        return "HPE P408i-p SR Gen10"
    if "p408i" in hay:
        return "HPE P408i-a SR Gen10"
    if "p816i" in hay:
        return "HPE P816i-a SR Gen10"
    if "p440ar" in hay:
        return "Smart Array P440ar"
    if "p840ar" in hay:
        return "Smart Array P840ar"
    if "p830i" in hay:
        return "Smart Array P830i"
    if "p460" in hay:
        return "UN RAID P460-B2"
    if "sas3008" in hay or "9300-8i" in hay:
        return "SAS 9300-8i"

    if "bcm5719" in hay or "netxtreme bcm5719" in hay:
        return "BCM5719 GE"
    if "i350" in hay:
        return "I350 GE"
    if "x722" in hay and "1gbe" in hay:
        return "X722 GE"
    if "x722" in hay:
        return "X722 10GE"
    if "82599" in hay:
        return "82599 10GE"
    if "x520" in hay:
        return "X520 10GE"
    if "x710" in hay:
        return "X710 10GE"
    if "xxv710" in hay:
        return "XXV710 25GE"
    if "57810" in hay:
        return "QLogic 57810 10 GE"
    if "537" in hay and ("10gb" in hay or "10g" in hay):
        return "HPE 537 10GE"
    if "57414" in hay or "netxtreme-e" in hay:
        return "BCM57414 25GE"
    if "connectx-6" in hay or "mt2892" in hay:
        return "ConnectX-6 25GE"
    if "connectx-5" in hay or "mt27800" in hay:
        return "ConnectX-5 25GE"
    if "connectx-4" in hay or "mt27710" in hay:
        return "ConnectX-4 25GE"
    return name


def component_category(row: dict) -> int | None:
    dtype = norm_text(row.get("Device Type")).lower()
    cls = norm_text(row.get("Device Class")).lower()
    name = norm_text(row.get("Device Name")).lower()
    hay = f"{dtype} {cls} {name}"

    if dtype == "vmnic" and "ethernet" in cls:
        return 2
    if dtype in {"vmhba", "raid"}:
        if any(token in hay for token in ["sata", "ahci", "boss", "non-volatile", "nvme", "volume management device"]):
            return None
        if "fibre channel" in cls:
            return 3
        if "raid bus controller" in cls or "serial attached scsi" in cls:
            return 1
    return None


def find_cert_rows(payload) -> list[dict]:
    rows = []
    if isinstance(payload, dict):
        if {"release", "driverName", "driverVersion", "firmwareVersion"}.issubset(payload.keys()):
            rows.append(payload)
        for value in payload.values():
            rows.extend(find_cert_rows(value))
    elif isinstance(payload, list):
        for item in payload:
            rows.extend(find_cert_rows(item))
    return rows


class BroadcomHclClient:
    def __init__(self, cache_path: Path):
        self.cache_path = cache_path
        if cache_path.exists():
            self.cache = json.loads(cache_path.read_text(encoding="utf-8"))
        else:
            self.cache = {"post": {}, "io_details": {}, "server": {}}

    def save(self) -> None:
        self.cache_path.write_text(json.dumps(self.cache, ensure_ascii=False, indent=2, sort_keys=True), encoding="utf-8")

    def post(self, path: str, body: dict | None = None) -> dict:
        key = json.dumps({"path": path, "body": body or {}}, ensure_ascii=False, sort_keys=True)
        if key in self.cache["post"]:
            return self.cache["post"][key]
        data = json.dumps(body or {}, ensure_ascii=False).encode("utf-8")
        req = urllib.request.Request(
            f"{BROADCOM_BASE}{path}",
            data=data,
            headers={
                "Accept": "application/json, text/plain, */*",
                "Content-Type": "application/json",
                "Origin": BROADCOM_BASE,
                "Referer": f"{BROADCOM_BASE}/search?persona=live",
                "USER-PERSONA": "live",
                "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/125.0 Safari/537.36",
            },
            method="POST",
        )
        last_error = None
        for attempt in range(3):
            try:
                with urllib.request.urlopen(req, timeout=45) as response:
                    payload = json.loads(response.read().decode("utf-8"))
                self.cache["post"][key] = payload
                time.sleep(0.1)
                return payload
            except (urllib.error.URLError, TimeoutError) as exc:
                last_error = exc
                time.sleep(1 + attempt)
        raise RuntimeError(f"Broadcom request failed: {path}: {last_error}")

    def view_results(
        self,
        program_id: str,
        filters: list[dict],
        keyword: list[str] | None = None,
        limit: int = 20,
        sort_by: str = "",
        sort_type: str = "ASC",
    ) -> dict:
        body = {"programId": program_id, "filters": filters, "keyword": keyword or [], "date": None}
        return self.post(f"/compguide/programs/viewResults?limit={limit}&page=1&sortBy={sort_by}&sortType={sort_type}", body)

    def view_details(self, program_id: str, product_id: str | int) -> dict:
        key = f"{program_id}:{product_id}"
        if key in self.cache["io_details"]:
            return self.cache["io_details"][key]
        payload = self.post(f"/compguide/programs/viewDetails?programId={program_id}&id={product_id}&filterBy=", None)
        self.cache["io_details"][key] = payload
        return payload

    def check_server(self, raw_platform: str, platform: str, versions: Iterable[str], cpus: Iterable[str]) -> tuple[str, str, str]:
        releases = sorted({esxi_release(v) for v in versions if v}, key=natural_key)
        cpu_series_values = sorted({cpu_series(cpu) for cpu in cpus if cpu_series(cpu)}, key=natural_key)
        cache_key = json.dumps(
            {"raw_platform": raw_platform, "platform": platform, "releases": releases, "cpu_series": cpu_series_values},
            ensure_ascii=False,
            sort_keys=True,
        )
        if (
            cache_key in self.cache["server"]
            and "link" in self.cache["server"][cache_key]
            and self.cache["server"][cache_key]["link"] != f"{BROADCOM_BASE}/search?persona=live&program=server"
        ):
            data = self.cache["server"][cache_key]
            return data["result"], data["advice"], data["link"]

        matched_all = True
        first_link = ""
        for release in releases:
            release_matched = False
            filters = [{"displayKey": "productReleaseVersion", "filterValues": [release]}]
            cpu_filter = cpu_series_values[:1]
            if cpu_filter:
                filters.append({"displayKey": "cpuSeries", "filterValues": cpu_filter})
            for term in server_search_terms(raw_platform, platform):
                response = self.view_results("server", filters, keyword=[term], limit=20, sort_by="partnerName", sort_type="ASC")
                candidates = []
                for item in response.get("data", {}).get("fieldValues", []):
                    models = item.get("model") or []
                    names = [m.get("name", "") if isinstance(m, dict) else str(m) for m in models]
                    if any(model_matches(name, platform) for name in names):
                        candidates.append((item, names[0] if names else platform))
                if candidates:
                    preferred = next((candidate for candidate in candidates if partner_matches(candidate[0].get("partnerName", ""), platform, raw_platform)), candidates[0])
                    item, model_name = preferred
                    release_matched = True
                    first_link = first_link or server_detail_url(item.get("uuid"), term, release, cpu_filter[0] if cpu_filter else "", model_name)
                    break
                if release_matched:
                    break
            matched_all = matched_all and release_matched

        if matched_all:
            result, advice = "检查结果：通过", "建议：保持当前BIOS版本"
        else:
            result, advice = "检查结果：不符合兼容性规范", "建议：人工确认服务器型号/ESXi兼容性"
        fallback_term = server_search_terms(raw_platform, platform)[0] if server_search_terms(raw_platform, platform) else platform
        fallback_release = releases[0] if releases else ""
        fallback_cpu = cpu_series_values[0] if cpu_series_values else ""
        link = first_link or server_search_url(fallback_term, fallback_release, fallback_cpu)
        self.cache["server"][cache_key] = {"result": result, "advice": advice, "link": link}
        return result, advice, link

    def io_candidates(
        self,
        vid: str,
        did: str,
        svid: str,
        ssid: str,
        driver: str,
        release: str,
        platform: str = "",
        raw_platform: str = "",
    ) -> tuple[list[dict], bool, str]:
        base_filters = [
            {"displayKey": "productReleaseVersion", "filterValues": [release]},
            {"displayKey": "vid", "filterValues": [vid.lower()]},
            {"displayKey": "did", "filterValues": [did.lower()]},
            {"displayKey": "svid", "filterValues": [svid.lower()]},
            {"displayKey": "maxSsid", "filterValues": [ssid.lower()]},
        ]
        filters = [{"displayKey": "driverName", "filterValues": [driver]}] + base_filters if driver else base_filters
        response = self.view_results("io", filters, limit=20)
        matched_with_driver = bool(response.get("data", {}).get("fieldValues"))
        if not matched_with_driver:
            response = self.view_results("io", base_filters, limit=20)

        field_values = response.get("data", {}).get("fieldValues", [])
        preferred_values = [item for item in field_values if partner_matches(item.get("brandName", ""), platform, raw_platform)]
        selected_values = preferred_values or field_values
        selected_product_id = selected_values[0].get("uuid") if selected_values else ""
        selected_link = io_detail_url(selected_product_id, vid, did, svid, ssid, release) if selected_product_id else io_search_url(vid, did, svid, ssid, release)

        candidates = []
        seen = set()
        for item in selected_values:
            product_id = item.get("uuid")
            if not product_id:
                continue
            details = self.view_details("io", product_id)
            for cert in find_cert_rows(details):
                if norm_text(cert.get("release")) != release:
                    continue
                key = (
                    norm_text(cert.get("driverName")),
                    norm_text(cert.get("driverVersion")),
                    norm_text(cert.get("firmwareVersion")),
                    norm_text(cert.get("type")),
                )
                if key in seen:
                    continue
                seen.add(key)
                candidates.append(
                    {
                        "driver": key[0],
                        "driver_version": clean_driver_version(key[1]),
                        "firmware": key[2],
                        "type": key[3],
                    }
                )
        return candidates, matched_with_driver, selected_link


def candidate_rank(candidate: dict) -> tuple:
    ctype = norm_text(candidate.get("type")).lower()
    return (
        1 if "partner async" in ctype or "oem" in normalize_version(candidate.get("driver_version", "")) else 0,
        version_parts(candidate.get("driver_version", "")),
        version_parts(candidate.get("firmware", "")),
    )


def best_candidate(candidates: list[dict]) -> dict | None:
    if not candidates:
        return None
    return max(candidates, key=candidate_rank)


def format_update_advice(
    best: dict | None,
    current_firmware: str = "",
    current_driver: str = "",
    current_driver_version: str = "",
    fallback: str = "建议：未查询到兼容版本，需人工确认",
) -> str:
    if not best:
        return fallback
    firmware = norm_text(best.get("firmware"))
    driver_name = norm_text(best.get("driver"))
    driver_version = norm_text(best.get("driver_version"))
    current_driver = norm_text(current_driver)
    current_driver_version = norm_text(current_driver_version)

    needs_firmware = bool(firmware) and not same_or_newer(current_firmware, firmware)
    needs_driver = bool(driver_name or driver_version) and (
        (driver_name and current_driver and driver_name != current_driver)
        or (driver_version and not same_or_newer(current_driver_version, driver_version))
    )

    parts = []
    if needs_firmware:
        parts.append(f"固件版本更新到{firmware}")
    if needs_driver:
        driver = " ".join(part for part in [driver_name, driver_version] if part)
        parts.append(f"驱动版本更新到{driver}")
    if parts:
        return "建议：" + "，".join(parts)
    return "建议：保持当前固件驱动版本"


def classify_io_component(
    client: BroadcomHclClient,
    comp: dict,
    host_versions: dict[str, str],
    host_platforms: dict[str, str],
    host_raw_platforms: dict[str, str],
) -> tuple[str, str, str]:
    statuses = []
    best_versions = []
    links = []
    releases = sorted({esxi_release(host_versions.get(host, "")) for host in comp["hosts"] if host_versions.get(host, "")}, key=natural_key)
    current_driver = norm_text(comp.get("driver"))
    current_driver_version = clean_driver_version(comp.get("driver_version"))
    current_firmware = norm_text(comp.get("firmware"))
    for host in comp["hosts"]:
        release = esxi_release(host_versions.get(host, ""))
        candidates, matched_with_driver, hcl_link = client.io_candidates(
            comp.get("vid", ""),
            comp.get("did", ""),
            comp.get("svid", ""),
            comp.get("ssid", ""),
            comp.get("driver", ""),
            release,
            host_platforms.get(host, ""),
            host_raw_platforms.get(host, ""),
        )
        if hcl_link:
            links.append(hcl_link)
        best = best_candidate(candidates)
        matching_current = [
            c
            for c in candidates
            if norm_text(c.get("driver")) == current_driver
            and normalize_version(c.get("driver_version")) == normalize_version(current_driver_version)
            and same_or_newer(current_firmware, c.get("firmware", ""))
        ]
        best_matches_current = bool(
            best
            and norm_text(best.get("driver")) == current_driver
            and same_or_newer(current_driver_version, best.get("driver_version", ""))
            and same_or_newer(current_firmware, best.get("firmware", ""))
        )

        if best_matches_current:
            statuses.append("pass")
        elif matching_current:
            statuses.append("nonbest")
            best_versions.append(best)
        elif candidates:
            statuses.append("update" if matched_with_driver else "incompatible")
            best_versions.append(best)
        else:
            statuses.append("incompatible")
            best_versions.append(None)

    status_set = set(statuses)
    best = best_candidate([b for b in best_versions if b])
    link = links[0] if links else io_search_url(comp.get("vid", ""), comp.get("did", ""), comp.get("svid", ""), comp.get("ssid", ""), releases[0] if releases else "")
    if status_set == {"pass"}:
        return "检查结果：通过", "建议：保持当前固件驱动版本", link
    if "pass" in status_set and status_set - {"pass"}:
        return "检查结果：部分主机非最佳版本", format_update_advice(best, current_firmware, current_driver, current_driver_version), link
    if status_set <= {"nonbest"}:
        advice = format_update_advice(best, current_firmware, current_driver, current_driver_version)
        if advice == "建议：保持当前固件驱动版本":
            return "检查结果：通过", advice, link
        return "检查结果：非最佳版本", advice, link
    if status_set <= {"update", "nonbest"}:
        advice = format_update_advice(best, current_firmware, current_driver, current_driver_version)
        if advice == "建议：保持当前固件驱动版本":
            return "检查结果：通过", advice, link
        return "检查结果：待更新", advice, link
    return "检查结果：不符合兼容性规范", format_update_advice(best, current_firmware, current_driver, current_driver_version, "建议：未查询到兼容版本，需人工确认"), link


def load_records(path: Path) -> list[dict]:
    wb = openpyxl.load_workbook(path, read_only=True, data_only=True)
    ws = wb.active
    rows = ws.iter_rows(values_only=True)
    headers = [norm_text(h) for h in next(rows)]
    records = []
    for values in rows:
        row = dict(zip(headers, values))
        if row.get("Name") and row.get("Cluster"):
            records.append(row)
    wb.close()
    return records


def group_hosts(records: list[dict]) -> dict[str, dict]:
    hosts: dict[str, dict] = {}
    for row in records:
        name = norm_text(row.get("Name"))
        if name not in hosts:
            hosts[name] = {
                "name": name,
                "cluster": norm_text(row.get("Cluster")),
                "platform": short_platform(row.get("Platform")),
                "raw_platform": norm_text(row.get("Platform")),
                "bios": norm_text(row.get("BIOS-Version")),
                "cpu": short_cpu(row.get("CPU Type")),
                "raw_cpu": norm_text(row.get("CPU Type")),
                "version": norm_text(row.get("Version")),
                "rows": [],
            }
        hosts[name]["rows"].append(row)
    return hosts


def ip_to_parts(ip: str):
    parts = ip.split(".")
    if len(parts) == 4 and all(p.isdigit() for p in parts):
        return tuple(int(p) for p in parts)
    return None


def compress_ips(ips: Iterable[str]) -> str:
    sorted_ips = sorted(set(ips), key=lambda x: ip_to_parts(x) or (999, 999, 999, 999, x))
    groups = []
    i = 0
    while i < len(sorted_ips):
        start = sorted_ips[i]
        parts = ip_to_parts(start)
        if parts is None:
            groups.append(start)
            i += 1
            continue
        j = i
        end_parts = parts
        while j + 1 < len(sorted_ips):
            next_parts = ip_to_parts(sorted_ips[j + 1])
            if next_parts and next_parts[:3] == end_parts[:3] and next_parts[3] == end_parts[3] + 1:
                j += 1
                end_parts = next_parts
            else:
                break
        if j == i:
            groups.append(start)
        else:
            groups.append(f"{'.'.join(map(str, parts[:3]))}.{parts[3]}-{end_parts[3]}")
        i = j + 1
    return "/".join(groups)


def join_values(values: Iterable[str]) -> str:
    return "/".join(sorted({v for v in values if v}, key=natural_key))


def component_records(hosts: list[dict]) -> list[dict]:
    by_key = defaultdict(lambda: {"hosts": set(), "category": 9})
    for host in hosts:
        seen_on_host = set()
        for row in host["rows"]:
            category = component_category(row)
            if category is None:
                continue
            short = component_short_name(row)
            hid = hardware_id(row)
            firmware = norm_text(row.get("Firmware Version"))
            driver = norm_text(row.get("Driver"))
            driver_version = clean_driver_version(row.get("Driver Version"))
            hcl_url = norm_text(row.get("HCL URL"))
            vid = norm_text(row.get("VID"))
            did = norm_text(row.get("DID"))
            svid = norm_text(row.get("SVID"))
            ssid = norm_text(row.get("SSID"))
            if not (vid and did and svid and ssid):
                vid, did = parse_vid_did(row.get("VID:DID"))
                svid, ssid = parse_vid_did(row.get("SVID:SSID"))
            key = (category, short, hid, firmware, driver, driver_version)
            if key in seen_on_host:
                continue
            seen_on_host.add(key)
            by_key[key]["hosts"].add(host["name"])
            by_key[key]["category"] = category
            by_key[key].setdefault("vid", vid.lower())
            by_key[key].setdefault("did", did.lower())
            by_key[key].setdefault("svid", svid.lower())
            by_key[key].setdefault("ssid", ssid.lower())
            if hcl_url and not (vid and did and svid and ssid):
                by_key[key].setdefault("hcl_url", hcl_url)

    records = []
    for (category, short, hid, firmware, driver, driver_version), data in by_key.items():
        records.append(
            {
                "category": category,
                "short": short,
                "hardware_id": hid,
                "firmware": firmware,
                "driver": driver,
                "driver_version": driver_version,
                "vid": data.get("vid", ""),
                "did": data.get("did", ""),
                "svid": data.get("svid", ""),
                "ssid": data.get("ssid", ""),
                "hcl_url": data.get("hcl_url", ""),
                "hosts": sorted(data["hosts"], key=natural_key),
            }
        )
    records.sort(key=lambda r: (r["category"], natural_key(r["short"]), natural_key(r["hardware_id"]), r["firmware"], r["driver"], r["driver_version"]))
    return records


def build_rows(records: list[dict], cache_path: Path = HCL_CACHE_JSON) -> dict:
    client = BroadcomHclClient(cache_path)
    hosts_by_name = group_hosts(records)
    hosts = list(hosts_by_name.values())
    block_map = defaultdict(list)
    for host in hosts:
        block_map[(host["cluster"], host["platform"])].append(host)

    rows = [[None, None, None, None, None, None]]
    hyperlinks = []
    validation = {
        "unique_hosts": len(hosts_by_name),
        "cluster_count": len({h["cluster"] for h in hosts}),
        "block_count": 0,
        "block_host_sum": 0,
        "excluded_device_hits": Counter(),
        "data_result_nonblank": 0,
        "result_counts": Counter(),
    }

    for (cluster, platform) in sorted(block_map, key=lambda k: (natural_key(k[0]), natural_key(k[1]))):
        block_hosts = sorted(block_map[(cluster, platform)], key=lambda h: natural_key(h["name"]))
        validation["block_count"] += 1
        validation["block_host_sum"] += len(block_hosts)

        bios = join_values(h["bios"] for h in block_hosts)
        cpus = join_values(h["cpu"] for h in block_hosts)
        versions = join_values(esxi_compact(h["version"], spaced=False) for h in block_hosts)
        device_versions = join_values(esxi_compact(h["version"], spaced=True) for h in block_hosts)
        host_versions = {h["name"]: h["version"] for h in block_hosts}
        host_platforms = {h["name"]: h["platform"] for h in block_hosts}
        host_raw_platforms = {h["name"]: h["raw_platform"] for h in block_hosts}
        server_result, server_advice, server_link = client.check_server(
            join_values(h["raw_platform"] for h in block_hosts),
            platform,
            (h["version"] for h in block_hosts),
            (h["raw_cpu"] for h in block_hosts),
        )

        rows.append(HEADERS[:])
        server_row_number = len(rows) + 1
        rows.append([cluster, platform, versions, platform, f"当前BIOS版本: {bios}" if bios else "", with_link(server_result, server_link)])
        if server_link:
            hyperlinks.append({"row": server_row_number, "col": 6, "url": server_link})
        rows.append([None, f"共{len(block_hosts)}台", None, cpus, None, server_advice])
        validation["result_counts"][server_result] += 1
        validation["result_counts"][server_advice] += 1
        validation["data_result_nonblank"] += 2

        for comp in component_records(block_hosts):
            firmware_text = f"当前固件版本：{comp['firmware']}" if comp["firmware"] else ""
            driver_text = " ".join(part for part in [comp["driver"], comp["driver_version"]] if part)
            driver_text = f"当前驱动版本：{driver_text}" if driver_text else ""
            host_range = compress_ips(comp["hosts"])
            comp_result, comp_advice, comp_link = classify_io_component(client, comp, host_versions, host_platforms, host_raw_platforms)
            comp_row_number = len(rows) + 1
            rows.append([None, host_range, device_versions, comp["short"], firmware_text, with_link(comp_result, comp_link)])
            if comp_link:
                hyperlinks.append({"row": comp_row_number, "col": 6, "url": comp_link})
            rows.append([None, None, None, comp["hardware_id"], driver_text, comp_advice])
            validation["result_counts"][comp_result] += 1
            validation["result_counts"][comp_advice] += 1
            validation["data_result_nonblank"] += 2

        rows.append([None, None, None, None, None, None])

    # Track excluded categories to make validation explicit.
    for row in records:
        dtype = norm_text(row.get("Device Type"))
        cls = norm_text(row.get("Device Class"))
        name = norm_text(row.get("Device Name"))
        if component_category(row) is None:
            hay = f"{dtype} {cls} {name}".lower()
            for label in ["vmgfx", "sata", "ahci", "boss", "nvme", "non-volatile"]:
                if label in hay:
                    validation["excluded_device_hits"][label] += 1

    validation["excluded_device_hits"] = dict(validation["excluded_device_hits"])
    validation["result_counts"] = dict(validation["result_counts"])
    validation["hyperlink_count"] = len(hyperlinks)
    client.save()
    return {"rows": rows, "hyperlinks": hyperlinks, "validation": validation}


def main() -> None:
    source = next(BASE_DIR.glob(f"*{SOURCE_KEY}*.xlsx"))
    payload = build_rows(load_records(source))
    OUTPUT_JSON.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(payload["validation"], ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
