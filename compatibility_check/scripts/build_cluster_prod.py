from __future__ import annotations

import json
import math
import re
from collections import Counter, defaultdict
from pathlib import Path

import openpyxl


BASE_DIR = Path(__file__).resolve().parents[1]
SOURCE_KEY = "221507"
OUTPUT_JSON = BASE_DIR / "cluster_prod_rows.json"


EXCLUDE_STORAGE_PATTERNS = [
    "sata",
    "ahci",
    "boss",
    "fch",
    "usb",
    "sd",
]


def norm_text(value) -> str:
    return re.sub(r"\s+", " ", str(value or "").strip())


def natural_key(value: str):
    return [int(part) if part.isdigit() else part.lower() for part in re.split(r"(\d+)", value or "")]


def short_platform(platform: str) -> str:
    p = norm_text(platform)
    replacements = [
        (r"^Dell Inc\. PowerEdge R740xd$", "Dell R740xd"),
        (r"^Dell Inc\. R740XD vSAN Ready Node$", "Dell R740xd"),
        (r"^Dell Inc\. PowerEdge R740$", "Dell R740"),
        (r"^HPE ProLiant DL380 Gen10$", "HPE DL380 Gen10"),
        (r"^HPE ProLiant DL580 Gen10$", "HPE DL580 Gen10"),
        (r"^HP ProLiant DL380 Gen9$", "HP DL380 Gen9"),
        (r"^HP ProLiant DL580 Gen9$", "HP DL580 Gen9"),
        (r"^New H3C Technologies Co\., Ltd\. UniServer R4900 G3$", "H3C R4900 G3"),
        (r"^New H3C Technologies Co\., Ltd\. R5300 G5$", "H3C R5300 G5"),
        (r"^H3C H3C UniServer R4900 G5$", "H3C R4900 G5"),
        (r"^H3C H3C UniServer R4900 G3$", "H3C R4900 G3"),
        (r"^H3C R4900 G3$", "H3C R4900 G3"),
        (r"^Nettrix R620 G30$", "Nettrix R620 G30"),
        (r"^Inspur SA5280M6$", "Inspur SA5280M6"),
        (r"^Suma X7450A0$", "Suma X7450A0"),
    ]
    for pattern, replacement in replacements:
        if re.match(pattern, p, flags=re.I):
            return replacement
    return p.replace("Dell Inc. PowerEdge", "Dell").replace("ProLiant", "").strip()


def platform_group(platform: str) -> str:
    return short_platform(platform)


def short_cpu(cpu: str) -> str:
    c = norm_text(cpu)
    intel = re.search(r"Intel\(R\) Xeon\(R\)\s+(?:CPU\s+)?(?:[A-Za-z]+\s+)?(Gold|Silver|Platinum|Bronze)\s+([0-9A-Za-z]+)", c, re.I)
    if intel:
        return f"Intel {intel.group(1).title()} {intel.group(2)}"
    xeon_e = re.search(r"Intel\(R\) Xeon\(R\)\s+CPU\s+(E[0-9]-[0-9A-Za-z]+(?:\s+v\d+)?)", c, re.I)
    if xeon_e:
        return f"Intel {xeon_e.group(1)}"
    amd = re.search(r"AMD EPYC\s+([0-9A-Za-z]+)", c, re.I)
    if amd:
        return f"AMD EPYC {amd.group(1)}"
    return c


def display_memory(value) -> str:
    if value is None or value == "":
        return ""
    number = float(value)
    known = [128, 192, 256, 384, 512, 768, 1024, 1536, 2048, 3072, 4096]
    closest = min(known, key=lambda x: abs(x - number))
    if abs(closest - number) <= max(2, closest * 0.01):
        return f"{closest}GB"
    return f"{int(round(number))}GB"


def device_short_name(name: str, device_class: str = "", driver: str = "") -> str:
    n = norm_text(name)
    c = norm_text(device_class)
    hay = f"{n} {c} {driver}".lower()

    if "qle2692" in hay:
        return "QLE2692"
    if "lpe16000" in hay:
        return "Emulex LPe16000"
    if "lpe32000" in hay:
        return "Emulex LPe32000"
    if "hba330" in hay:
        return "HBA330"
    if "h730p" in hay:
        return "PERC H730P"
    if "h755" in hay:
        return "PERC H755"
    if "mega" in hay and "9560" in hay:
        return "MegaRAID 9560"
    if "megaraid" in hay:
        return "MegaRAID SAS"
    if "p408i" in hay:
        return "HPE P408i-a SR Gen10"
    if "p816i" in hay:
        return "HPE P816i-a SR Gen10"
    if "e208i" in hay:
        return "HPE E208i-p SR Gen10"
    if "p440ar" in hay:
        return "Smart Array P440ar"
    if "p840ar" in hay:
        return "Smart Array P840ar"
    if "sas3008" in hay:
        return "SAS3008"
    if "nvme" in hay:
        if "pm9" in hay or "sm9" in hay:
            return "NVMe SM981/PM981/PM983"
        if "marvell" in hay or "nr2241" in hay:
            return "NVMe Marvell NR2241"
        return "NVMe"

    if "bcm5719" in hay or "netxtreme bcm5719" in hay:
        return "BCM5719 GE"
    if "i350" in hay:
        return "I350 GE"
    if "x722" in hay and ("1gbe" in hay or "1gbe" in n.lower()):
        return "X722 GE"
    if "x722" in hay:
        return "X722 10GE"
    if "82599" in hay:
        return "82599 10GE"
    if "x520" in hay:
        return "X520 10GE"
    if "x710" in hay:
        return "X710 10GE"
    if "57810" in hay:
        return "QLogic 57810 10GE"
    if "q57810" in hay:
        return "Q57810 10GE"
    if "537" in hay and ("10gb" in hay or "10g" in hay):
        return "HPE537 10GE"
    if "57414" in hay or "netxtreme-e" in hay:
        return "BCM57414 25GE"
    if "connectx-4" in hay or "mt27710" in hay:
        return "ConnectX-4 25GE"
    if "connectx-5" in hay:
        return "ConnectX-5 25GE"
    if "connectx-6" in hay:
        return "ConnectX-6 25GE"
    if "ethernet controller xxv710" in hay or "xxv710" in hay:
        return "XXV710 25GE"
    if "gigabit" in hay:
        return re.sub(r"\s+", " ", n.replace("Network Connection", "")).strip() + " GE"
    return n


def should_include_storage(row: dict) -> bool:
    dtype = norm_text(row.get("Device Type")).lower()
    if dtype != "vmhba":
        return False
    name = norm_text(row.get("Device Name")).lower()
    driver = norm_text(row.get("Driver")).lower()
    cls = norm_text(row.get("Device Class")).lower()
    hay = f"{name} {driver} {cls}"
    if any(pattern in hay for pattern in EXCLUDE_STORAGE_PATTERNS):
        return False
    return True


def switch_traffic(cluster: str, switch_name: str) -> str:
    upper = norm_text(switch_name).upper()
    if "MGMT" in upper or "MGT" in upper or "MANAGE" in upper:
        label = "管理、vMotion、备份"
        if "VSAN" in norm_text(cluster).upper():
            label += "、vSAN流量"
        return label
    return "业务流量"


def load_records(path: Path) -> list[dict]:
    wb = openpyxl.load_workbook(path, read_only=True, data_only=True)
    ws = wb.active
    rows = ws.iter_rows(values_only=True)
    headers = [norm_text(h) for h in next(rows)]
    records = []
    for values in rows:
        row = dict(zip(headers, values))
        if row.get("Name"):
            records.append(row)
    wb.close()
    return records


def per_host_device_counts(host_rows: list[dict], dtype: str, storage: bool = False) -> Counter:
    counts = Counter()
    for row in host_rows:
        if norm_text(row.get("Device Type")).lower() != dtype:
            continue
        if storage and not should_include_storage(row):
            continue
        label = device_short_name(row.get("Device Name"), row.get("Device Class"), row.get("Driver"))
        if label:
            counts[label] += 1
    return counts


def summarize_device_counts(hosts: list[dict], dtype: str, storage: bool = False) -> list[str]:
    variants = defaultdict(Counter)
    for host in hosts:
        counts = per_host_device_counts(host["rows"], dtype, storage)
        for name, count in counts.items():
            variants[name][count] += 1

    parts = []
    for name in sorted(variants, key=natural_key):
        count_options = sorted(variants[name])
        count_text = "/".join(str(c) for c in count_options)
        parts.append(f"{count_text}*{name}")
    return parts


def summarize_vswitches(cluster: str, hosts: list[dict]) -> list[str]:
    by_switch = defaultdict(Counter)
    for host in hosts:
        switch_to_nics = defaultdict(list)
        for row in host["rows"]:
            if norm_text(row.get("Device Type")).lower() != "vmnic":
                continue
            switch_name = norm_text(row.get("vSwitch"))
            if not switch_name:
                continue
            switch_to_nics[switch_name].append(norm_text(row.get("Device")))
        for switch_name, nics in switch_to_nics.items():
            ordered = sorted(nics, key=natural_key)
            by_switch[switch_name]["+".join(ordered)] += 1

    output = []
    for switch_name in sorted(by_switch, key=natural_key):
        uplinks = "/".join(combo for combo, _ in by_switch[switch_name].most_common())
        output.append(f"{switch_name}: {switch_traffic(cluster, switch_name)}, {uplinks}")
    return output


def group_hosts(records: list[dict]) -> dict[str, list[dict]]:
    hosts = {}
    for row in records:
        name = norm_text(row.get("Name"))
        if name not in hosts:
            hosts[name] = {
                "name": name,
                "cluster": norm_text(row.get("Cluster")),
                "platform": norm_text(row.get("Platform")),
                "platform_group": platform_group(row.get("Platform")),
                "memory": row.get("Memory Total (GB)"),
                "cpu": norm_text(row.get("CPU Type")),
                "version": norm_text(row.get("Version")),
                "rows": [],
            }
        hosts[name]["rows"].append(row)
    return hosts


def build_rows(records: list[dict]) -> dict:
    hosts_by_name = group_hosts(records)
    hosts = [host for host in hosts_by_name.values() if host["cluster"]]
    clusters = defaultdict(list)
    for host in hosts:
        clusters[host["cluster"]].append(host)

    rows = [[None, None, None, None, None], ["集群名称", "主机数量", "ESXi版本", "主机配置", "虚拟交换机"]]
    validation_groups = []

    for cluster in sorted(clusters, key=natural_key):
        cluster_hosts = clusters[cluster]
        by_model = defaultdict(list)
        for host in cluster_hosts:
            by_model[host["platform_group"]].append(host)

        cluster_started = False
        for model in sorted(by_model, key=natural_key):
            model_hosts = by_model[model]
            versions = sorted({h["version"] for h in model_hosts if h["version"]}, key=natural_key)
            cpus = sorted({short_cpu(h["cpu"]) for h in model_hosts if h["cpu"]}, key=natural_key)
            memories = sorted({display_memory(h["memory"]) for h in model_hosts if h["memory"]}, key=natural_key)
            storage_parts = summarize_device_counts(model_hosts, "vmhba", storage=True)
            nic_parts = summarize_device_counts(model_hosts, "vmnic")
            config_parts = [
                model,
                "/".join(cpus),
                "/".join(memories),
                *storage_parts,
                *nic_parts,
            ]
            config = ", ".join(part for part in config_parts if part)
            switches = summarize_vswitches(cluster, model_hosts) or [""]

            first_switch = True
            for switch_line in switches:
                rows.append([
                    cluster if not cluster_started else None,
                    len(model_hosts) if first_switch else None,
                    "/".join(versions) if first_switch else None,
                    config if first_switch else None,
                    switch_line,
                ])
                cluster_started = True
                first_switch = False

            validation_groups.append(
                {
                    "cluster": cluster,
                    "model": model,
                    "host_count": len(model_hosts),
                    "hosts": [h["name"] for h in sorted(model_hosts, key=lambda h: natural_key(h["name"]))],
                    "switch_lines": switches,
                }
            )

    covered_switch_nics = 0
    total_switch_nics = 0
    for host in hosts:
        for row in host["rows"]:
            if norm_text(row.get("Device Type")).lower() == "vmnic" and norm_text(row.get("vSwitch")):
                total_switch_nics += 1
                covered_switch_nics += 1

    return {
        "rows": rows,
        "validation": {
            "unique_hosts": len(hosts),
            "cluster_count": len(clusters),
            "source_switch_nics": total_switch_nics,
            "covered_switch_nics": covered_switch_nics,
            "cluster_host_counts": {cluster: len(clusters[cluster]) for cluster in sorted(clusters, key=natural_key)},
            "groups": validation_groups,
        },
    }


def main() -> None:
    source = next(BASE_DIR.glob(f"*{SOURCE_KEY}*.xlsx"))
    payload = build_rows(load_records(source))
    OUTPUT_JSON.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(payload["validation"], ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
