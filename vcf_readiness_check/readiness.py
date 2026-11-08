#!/usr/bin/env python3
"""Conservative, offline evaluation of a normalized PowerCLI inventory."""

from __future__ import annotations

import argparse
import json
import re
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

CONFIG = "https://techdocs.broadcom.com/us/en/vmware-cis/vcf/vcf-9-0-and-later/9-1/deployment/converging-your-existing-vsphere-infrastructure-to-a-vcf-or-vvf-platform-/supported-and-not-supported-configurations.html"
SCENARIO = "https://techdocs.broadcom.com/us/en/vmware-cis/vcf/vcf-9-0-and-later/9-1/deployment/converging-your-existing-vsphere-infrastructure-to-a-vcf-or-vvf-platform-/supported-scenarios-to-converge-to-vcf/converge-your-existing-vcenter-instance-esx-hosts-vrealize-suite-lifecycle-manager-vmware-aria-operations-and-vmware-aria-automation.html"
BACK_IN_TIME = "https://knowledge.broadcom.com/external/article/450972"
BACK_IN_TIME_911 = "https://knowledge.broadcom.com/external/article/448135"
VC_BUILDS = "https://knowledge.broadcom.com/external/article/326316"
ESX_BUILDS = "https://knowledge.broadcom.com/external/article/316595"
HCL = "https://compatibilityguide.broadcom.com/"
INTEROP = "https://interopmatrix.broadcom.com/"

PASS, FAIL, WARN, UNKNOWN, NA = "通过", "不通过", "警告", "待确认", "不适用"
PROFILES = ("简单部署", "高可用部署")


def text(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, (dict, list)):
        return json.dumps(value, ensure_ascii=False, sort_keys=True)
    return str(value)


def version(value: Any) -> tuple[int, ...] | None:
    if not isinstance(value, (str, int, float)):
        return None
    match = re.search(r"\d+(?:\.\d+)+", str(value))
    return tuple(map(int, match.group().split("."))) if match else None


def at_least(value: Any, minimum: tuple[int, ...]) -> bool | None:
    parsed = version(value)
    if parsed is None:
        return None
    width = max(len(parsed), len(minimum))
    return parsed + (0,) * (width - len(parsed)) >= minimum + (0,) * (width - len(minimum))


def to_int(value: Any) -> int | None:
    try:
        return int(value) if value is not None and str(value).strip() else None
    except (ValueError, TypeError):
        return None


def as_bool(value: Any) -> bool | None:
    return value if isinstance(value, bool) else None


def safe_list(value: Any) -> list:
    return value if isinstance(value, list) else []


def safe_dict(value: Any) -> dict:
    return value if isinstance(value, dict) else {}


def validate_manual(manual: Any) -> dict:
    """Accept only documented facts, never credentials or arbitrary payloads."""
    if not isinstance(manual, dict):
        raise ValueError("Manual input must be a JSON object")
    allowed = {"nsx_registered", "nsx_version", "elm_enabled", "vcha_enabled", "sddc_registered",
               "aria_operations", "aria_automation", "aria_lifecycle", "principal_storage",
               "new_management_components", "clusters", "vmkernel_tep"}
    if set(manual) - allowed:
        raise ValueError("Manual input contains unsupported keys; do not put credentials in this file")
    for key in ("nsx_registered", "elm_enabled", "vcha_enabled", "sddc_registered", "new_management_components"):
        if manual.get(key) is not None and not isinstance(manual[key], bool):
            raise ValueError(f"{key} must be true, false or null")
    for key in ("nsx_version", "aria_lifecycle"):
        if manual.get(key) is not None and (not isinstance(manual[key], str) or len(manual[key]) > 120):
            raise ValueError(f"{key} must be a short string or null")
    if manual.get("principal_storage") not in (None, "vsan", "external"):
        raise ValueError("principal_storage must be vsan, external or null")
    for key in ("aria_operations", "aria_automation"):
        value = manual.get(key)
        if value is None:
            continue
        if not isinstance(value, dict) or set(value) - {"present", "version"}:
            raise ValueError(f"{key} must contain only present and version")
        if value.get("present") is not None and not isinstance(value["present"], bool):
            raise ValueError(f"{key}.present must be true, false or null")
        if value.get("version") is not None and (not isinstance(value["version"], str) or len(value["version"]) > 80):
            raise ValueError(f"{key}.version must be a short string or null")
    clusters = manual.get("clusters", {})
    if not isinstance(clusters, dict):
        raise ValueError("clusters must be an object keyed by cluster ID or name")
    for facts in clusters.values():
        if not isinstance(facts, dict) or set(facts) - {"witness_separate_zone", "fault_domain_host_counts"}:
            raise ValueError("Unsupported cluster fact")
        if facts.get("witness_separate_zone") is not None and not isinstance(facts["witness_separate_zone"], bool):
            raise ValueError("witness_separate_zone must be true, false or null")
        counts = facts.get("fault_domain_host_counts")
        if counts is not None and (not isinstance(counts, list) or len(counts) != 2 or
                                   any(type(n) is not int or n < 0 for n in counts)):
            raise ValueError("fault_domain_host_counts must be two non-negative integers")
    vmks = manual.get("vmkernel_tep", {})
    if not isinstance(vmks, dict) or any(not isinstance(v, dict) for v in vmks.values()):
        raise ValueError("vmkernel_tep must map host names to VMkernel names and booleans")
    if any(type(flag) is not bool for adapters in vmks.values() for flag in adapters.values()):
        raise ValueError("vmkernel_tep entries must be true or false")
    return manual


class Evaluator:
    def __init__(self, inventory: dict, manual: dict, target: str):
        self.inventory = safe_dict(inventory)
        self.manual = validate_manual(manual)
        self.target = target
        self.results: list[dict[str, str]] = []

    def add(self, rule: str, category: str, obj: str, status: str, observed: Any,
            expected: str, recommendation: str = "", source: str = CONFIG,
            profile: str = "共同") -> None:
        self.results.append({"id": rule, "category": category, "object": obj,
                             "profile": profile, "status": status,
                             "observed": text(observed) or "未采集", "expected": expected,
                             "recommendation": recommendation, "source": source})

    def fact(self, name: str, observed: Any) -> tuple[Any, str]:
        """Never silently override an observed value with contradictory input."""
        supplied = self.manual.get(name)
        if supplied is None:
            return observed, "自动采集" if observed is not None else "未采集"
        if observed is not None and supplied != observed:
            return None, f"自动采集={text(observed)}，人工录入={text(supplied)}，两者冲突"
        return supplied, "人工录入" if observed is None else "自动采集及人工确认"

    def boolean_rule(self, rule: str, label: str, name: str, observed: Any,
                     bad_value: bool, recommendation: str) -> None:
        value, origin = self.fact(name, as_bool(observed))
        status = UNKNOWN if value is None else (FAIL if value == bad_value else PASS)
        self.add(rule, "vCenter", label, status, f"{text(value) or '未知'}（{origin}）",
                 f"{label}应为{'否' if bad_value else '是'}", recommendation)

    def check_versions(self) -> None:
        vc = safe_dict(self.inventory.get("vcenter"))
        vc_version = vc.get("version")
        parsed = version(vc_version)
        build = to_int(vc.get("build"))
        supported = at_least(vc_version, (8, 0, 3))
        if supported and parsed and parsed[:3] == (8, 0, 3):
            supported = build >= 24091160 if build is not None else None
        self.add("VC-VERSION", "版本", text(vc.get("name")) or "vCenter",
                 UNKNOWN if supported is None else (PASS if supported else FAIL),
                 f"{text(vc_version)} build {text(build)}", "至少 vCenter 8.0 Update 3a；还需核对精确升级路径",
                 "核对 vCenter 版本与构建号，按官方场景先升级。", SCENARIO)

        self.check_upgrade_path("vCenter", text(vc.get("name")) or "vCenter", vc_version, build)
        hosts = safe_list(self.inventory.get("hosts"))
        if not hosts:
            self.add("HOST-INVENTORY", "版本", "所有 ESX 主机", UNKNOWN, "无主机数据",
                     "覆盖 vCenter 管理的全部主机", "检查清单权限及连接。")
        for host in hosts:
            host = safe_dict(host)
            hv = host.get("version")
            floor = at_least(hv, (8, 0, 3))
            name = text(host.get("name")) or "未命名主机"
            self.add("ESX-VERSION", "版本", name,
                     UNKNOWN if floor is None else (PASS if floor else FAIL),
                     f"{text(hv)} build {text(host.get('build'))}", "至少 ESX 8.0 Update 3",
                     "按官方路径升级主机。", SCENARIO)
            self.check_upgrade_path("ESX", name, hv, to_int(host.get("build")))

    def check_upgrade_path(self, kind: str, name: str, value: Any, build: int | None) -> None:
        parsed = version(value)
        # Exact, documented GA builds only. Other builds require the live matrix.
        known = {"vCenter": {25413364: "8.0 U3j", 25600417: "8.0 U3k"},
                 "ESX": {25429389: "8.0 U3j", 25595708: "8.0 U3k"}}
        label = known[kind].get(build)
        observed = f"{text(value)} build {text(build)}" + (f" ({label})" if label else "")
        if label and self.target == "9.1.0.0":
            status = FAIL
            advice = "该构建不能直接升级或收敛至 9.1.0.0；核对受支持的目标版本。"
        elif label and self.target == "9.1.1.0":
            status = PASS
            advice = "此项只确认所列构建的版本路径；其余前置条件仍需检查。"
        else:
            status = UNKNOWN
            advice = "在互操作性矩阵中显示补丁版本，确认源和目标的精确构建。"
        if parsed is None:
            status = UNKNOWN
        self.add("VERSION-PATH", "升级路径", name, status, observed,
                 f"{kind} 当前构建到 VCF {self.target} 的受支持路径", advice,
                 BACK_IN_TIME_911 if self.target == "9.1.1.0" else BACK_IN_TIME)

    def check_components(self) -> None:
        nsx = safe_dict(self.inventory.get("nsx"))
        vc = safe_dict(self.inventory.get("vcenter"))
        if nsx.get("queried"):
            self.add("NSX-CONNECTION", "NSX", text(nsx.get("server")) or "NSX Manager",
                     PASS if nsx.get("version") else UNKNOWN,
                     f"版本={text(nsx.get('version'))}；集群状态={text(nsx.get('cluster_status'))}",
                     "读取 NSX 版本、集群状态和 Compute Manager 关联",
                     "检查 NSX 只读凭据、证书和网络；状态仍需在 NSX 中复核。", SCENARIO)
        self.add("NSX-MULTIPLE", "NSX", text(vc.get("name")) or "vCenter", UNKNOWN,
                 "单个 NSX Manager 的查询不能证明没有其他注册", "一个 vCenter 不由多个 NSX Manager 管理",
                 "核对 vCenter 的所有 NSX 注册。", CONFIG)
        registered, origin = self.fact("nsx_registered", as_bool(nsx.get("vc_registered")))
        self.add("NSX-REGISTRATION", "NSX", text(vc.get("name")) or "vCenter",
                 UNKNOWN if registered is None else PASS,
                 f"{text(registered) or '未知'}（{origin}）", "确认已有 NSX 注册状态",
                 "确认所有关联的 NSX Manager；单个 NSX 查询不能证明其他 Manager 不存在。", SCENARIO)
        if registered is False:
            ready = at_least(vc.get("version"), (9, 1))
            self.add("VC-NO-NSX", "版本", "无 NSX 注册的 vCenter",
                     UNKNOWN if ready is None else (PASS if ready else FAIL), vc.get("version"),
                     "无已有 NSX 注册时，收敛前先升级 vCenter 至 9.1.x",
                     "先按官方升级路径升级 vCenter。", SCENARIO)
        elif registered is None:
            self.add("VC-NO-NSX", "版本", "vCenter/NSX 前置条件", UNKNOWN, "NSX 注册状态未知",
                     "先确认是否有已有 NSX 注册", "确认注册状态后重跑。", SCENARIO)
        else:
            nsx_version, nsx_version_origin = self.fact("nsx_version", nsx.get("version") or None)
            floor = at_least(nsx_version, (4, 2, 1))
            self.add("NSX-VERSION", "NSX", text(nsx.get("server")) or "NSX Manager",
                     UNKNOWN if floor is None else (PASS if floor else FAIL), f"{text(nsx_version) or '未知'}（{nsx_version_origin}）",
                     "已有 NSX 至少为 4.2.1，且路径须受目标版本支持",
                     "确认 NSX 版本及互操作性矩阵。", SCENARIO)
            parsed = version(nsx_version)
            known_nsx = parsed == (4, 2, 4, 0, 0, 25410638)
            if known_nsx and self.target == "9.1.0.0":
                status, advice = FAIL, "NSX 4.2.4 存在 9.1.0 回退版本限制。"
            elif known_nsx and self.target == "9.1.1.0":
                status, advice = PASS, "此项仅确认已记录的回退版本限制已解除。"
            else:
                status, advice = UNKNOWN, "核对 NSX 精确构建到目标版本的互操作性矩阵。"
            self.add("NSX-PATH", "升级路径", text(nsx.get("server")) or "NSX Manager",
                     status, nsx_version, f"NSX 到 VCF {self.target} 的版本路径", advice, BACK_IN_TIME_911)

        for key, label, minimum in (
            ("aria_operations", "Aria Operations", (8, 18, 6) if self.target.startswith("9.1.1") else (8, 18)),
            ("aria_automation", "Aria Automation", (8, 18, 1)),
        ):
            component = safe_dict(self.manual.get(key))
            present = as_bool(component.get("present"))
            value = component.get("version")
            meets = at_least(value, minimum) if present is True else None
            state = NA if present is False else (UNKNOWN if meets is None else (PASS if meets else FAIL))
            self.add(key.upper(), "Aria", label, state,
                     "人工确认不存在" if present is False else f"人工录入版本：{text(value) or '未知'}",
                     "最低版本 " + ".".join(map(str, minimum)),
                     "按对应场景检查组件版本和前置升级顺序。", SCENARIO)
        self.add("ARIA-LIFECYCLE", "Aria", "Suite Lifecycle / Identity", UNKNOWN,
                 self.manual.get("aria_lifecycle") or "未提供", "确认组件身份、版本及依赖关系",
                 "结合官方场景和升级规划工具确认。", SCENARIO)

    def check_vcenter(self) -> None:
        vc = safe_dict(self.inventory.get("vcenter"))
        if "connection_ok" in vc:
            connected = as_bool(vc.get("connection_ok"))
            self.add("VC-CONNECTION", "vCenter", text(vc.get("name")) or "vCenter",
                     PASS if connected is True else UNKNOWN, "已连接" if connected else "未连接",
                     "能够使用只读账号连接目标 vCenter", "核对网络、TLS 证书和只读账号。")
        for error in safe_list(self.inventory.get("collection_errors")):
            error = safe_dict(error)
            source = text(error.get("source")) or "未知数据源"
            advice = "检查权限、网络和接口版本后重试。"
            reference = CONFIG
            if error.get("type") == "PermissionDenied" and source == "vCenter topology":
                advice = "请管理员核对 vCenter 拓扑 API 所需的 System.Read 读取权限及其作用范围。"
                reference = "https://developer.broadcom.com/xapis/vsphere-automation-api/latest/api/vcenter/topology/nodes/get/"
            elif error.get("type") == "PermissionDenied" and source.startswith("vLCM "):
                advice = "请管理员核对集群的 VcIntegrity.lifecycleSettings.Read 读取权限及其作用范围。"
                reference = "https://developer.broadcom.com/xapis/vsphere-automation-api/latest/api/esx/settings/clusters/cluster/enablement/software/get/"
            self.add("COLLECTION-ERROR", "采集", source, UNKNOWN,
                     text(error.get("type")) or "采集失败", "完成对应数据的只读采集",
                     advice, reference)
        if self.inventory.get("certificate_validation") is False:
            self.add("CERTIFICATE-VALIDATION", "安全", "连接证书", WARN, "本次显式跳过证书验证",
                     "信任并验证 vCenter 和 NSX 的 TLS 证书", "建立受信任证书链后重新运行。")
        self.boolean_rule("ELM", "Enhanced Linked Mode", "elm_enabled", vc.get("elm_enabled"), True,
                          "收敛前按官方流程处理 ELM。")
        self.boolean_rule("VCHA", "vCenter High Availability", "vcha_enabled", vc.get("vcha_enabled"), True,
                          "按官方流程处理 VCHA。")
        self.boolean_rule("SDDC", "已有 SDDC Manager 关联", "sddc_registered", vc.get("sddc_registered"), True,
                          "已受 SDDC Manager 管理的环境应按对应升级路径处理。")
        clusters = safe_list(self.inventory.get("clusters"))
        primary = text(vc.get("primary_cluster_id"))
        cluster_ids = {text(safe_dict(c).get("id")) for c in clusters}
        if primary and primary in cluster_ids:
            self.add("VC-PLACEMENT", "vCenter", "vCenter 虚拟机位置", PASS,
                     f"{text(vc.get('vm_name'))}；主集群 {primary}", "vCenter VM 由此 vCenter 管理")
        else:
            self.add("VC-PLACEMENT", "vCenter", "vCenter 虚拟机位置", UNKNOWN,
                     vc.get("vm_name") or "未唯一识别", "vCenter VM 位于自身管理的集群",
                     "指定 vCenter 虚拟机名称并确认其归属。")
        networks = vc.get("vm_networks")
        if not isinstance(networks, list) or not networks:
            network_status = UNKNOWN
        else:
            kinds = [text(safe_dict(n).get("switch_kind")).lower() for n in networks]
            network_status = PASS if all(k == "vds" for k in kinds) else (FAIL if len(kinds) == 1 and kinds[0] == "standard" else UNKNOWN)
        self.add("VC-VM-NETWORK", "网络", "vCenter 虚拟机网络", network_status, networks,
                 "vCenter 部署网络使用 VDS", "确认管理网卡并按官方流程迁移至 VDS。",
                 "https://knowledge.broadcom.com/external/article/441146")
        self.add("INVENTORY-VISIBILITY", "vCenter", "清单权限", UNKNOWN,
                 "vCenter 可能按权限过滤对象", "账号可读取整个 vCenter 的清单及配置",
                 "确认只读账号对全部数据中心、集群和主机具有可见性。")

    def check_clusters(self) -> None:
        clusters = safe_list(self.inventory.get("clusters"))
        hosts = {text(safe_dict(h).get("id")): safe_dict(h) for h in safe_list(self.inventory.get("hosts"))}
        vc = safe_dict(self.inventory.get("vcenter"))
        if not clusters:
            self.add("CLUSTER-INVENTORY", "计算", "集群", UNKNOWN, "未采集到集群",
                     "至少存在符合管理域要求的集群", "检查连接和清单权限。")
        for c in clusters:
            c = safe_dict(c)
            name = text(c.get("name")) or "未命名集群"
            ids = c.get("host_ids")
            count = len(ids) if isinstance(ids, list) else None
            single = count == 1
            if count == 1:
                self.add("SINGLE-HOST", "计算", name, WARN, "单主机集群",
                         "另有符合要求的集群时允许单主机集群，生命周期需人工管理",
                         "确认存在合格主集群并规划手动生命周期管理。")
            drs_enabled = as_bool(c.get("drs_enabled"))
            drs_mode = text(c.get("drs_automation")).lower().replace(" ", "")
            if single:
                drs_status = NA
            elif count is None or count == 0 or drs_enabled is None or (drs_enabled and not drs_mode):
                drs_status = UNKNOWN
            elif not drs_enabled or drs_mode not in {"fullyautomated", "fullyautomatedmode"}:
                drs_status = FAIL
            else:
                drs_status = PASS
            self.add("DRS", "计算", name, drs_status, f"enabled={text(drs_enabled)}; mode={drs_mode}",
                     "适用集群使用全自动 DRS", "将适用集群的 DRS 设置为全自动。")
            image = as_bool(c.get("lifecycle_image"))
            status = NA if single else (UNKNOWN if image is None else (PASS if image else FAIL))
            self.add("VLCM", "计算", name, status, image, "适用集群使用 vSphere Lifecycle Manager 映像",
                     "确认 vLCM 映像状态；基线集群应按文档转换。")
            self.check_shared_storage(c, hosts)
            self.check_vsan(c, count)
        for host in hosts.values():
            if text(host.get("parent_type")) == "ComputeResource":
                self.add("STANDALONE-HOST", "计算", text(host.get("name")), WARN, "独立 ESX 主机",
                         "另有符合要求的集群时允许独立主机，生命周期需人工管理",
                         "确认存在合格主集群并规划手动生命周期管理。")
        self.check_primary_profiles(clusters, vc)

    def check_shared_storage(self, cluster: dict, hosts: dict) -> None:
        name = text(cluster.get("name")) or "集群"
        ids = cluster.get("host_ids")
        stores = self.inventory.get("datastores")
        if not isinstance(ids, list) or not ids or not isinstance(stores, list):
            self.add("SHARED-STORAGE", "存储", name, UNKNOWN, "主机或数据存储未完整采集",
                     "至少一个数据存储对集群所有主机可访问且可写", "检查数据存储挂载权限。")
            return
        ids = [text(i) for i in ids]
        incomplete = not stores or any(i not in hosts or text(hosts[i].get("connection_state")).lower() != "connected" for i in ids)
        shared = []
        for ds in stores:
            ds = safe_dict(ds)
            mounts = ds.get("mounts")
            if not isinstance(mounts, list):
                incomplete = True
                continue
            by_host = {text(safe_dict(m).get("host_id")): safe_dict(m) for m in mounts}
            for host_id in ids:
                m = by_host.get(host_id)
                if m is not None and (m.get("accessible") is None or m.get("mounted") is None or not m.get("access_mode")):
                    incomplete = True
            if all(i in by_host and by_host[i].get("accessible") is True and by_host[i].get("mounted") is True
                   and text(by_host[i].get("access_mode")).lower() == "readwrite" for i in ids):
                shared.append(text(ds.get("name")))
        status = PASS if shared else (UNKNOWN if incomplete else FAIL)
        self.add("SHARED-STORAGE", "存储", name, status, ", ".join(shared) or "未找到全主机可写存储",
                 "至少一个数据存储对集群所有主机可访问且可写", "检查各主机存储挂载和访问模式。")

    def check_vsan(self, cluster: dict, count: int | None) -> None:
        name = text(cluster.get("name")) or "集群"
        vsan = dict(safe_dict(cluster.get("vsan")))
        cluster_facts = safe_dict(self.manual.get("clusters"))
        supplied = safe_dict(cluster_facts.get(text(cluster.get("id"))) or cluster_facts.get(name))
        for key in ("witness_separate_zone", "fault_domain_host_counts"):
            if key in supplied:
                vsan[key] = supplied[key] if vsan.get(key) in (None, supplied[key]) else None
        enabled = as_bool(vsan.get("enabled"))
        stretched = as_bool(vsan.get("stretched"))
        if enabled is False:
            self.add("VSAN-TOPOLOGY", "vSAN", name, NA, "未启用 vSAN", "检查适用的 vSAN 拓扑")
            return
        if enabled is None or stretched is None:
            self.add("VSAN-TOPOLOGY", "vSAN", name, UNKNOWN, "vSAN 或拉伸状态未采集",
                     "核对拉伸、ROBO 和 witness 配置", "检查 vSAN 查询权限。")
            return
        if not stretched:
            self.add("VSAN-TOPOLOGY", "vSAN", name, PASS, "非拉伸 vSAN", "检查适用的 vSAN 拓扑")
            return
        witness = as_bool(vsan.get("witness_present"))
        if count == 2:
            cpu = to_int(vsan.get("admission_cpu_percent"))
            mem = to_int(vsan.get("admission_memory_percent"))
            if witness is False or (cpu is not None and cpu < 50) or (mem is not None and mem < 50):
                status = FAIL
            else:
                # Two-node vSAN topology can overlap with stretched-cluster validation;
                # primary-cluster eligibility requires the official installer.
                status = UNKNOWN
            self.add("VSAN-ROBO", "vSAN", name, status,
                     f"2 主机；witness={text(witness)}；CPU={text(cpu)}%；内存={text(mem)}%",
                     "ROBO 简单部署、独立 witness，CPU 和内存准入控制均至少 50%",
                     "结合主集群位置与 VCF Installer 预检查确认。")
            return
        counts = vsan.get("fault_domain_host_counts")
        zone_ok = vsan.get("witness_separate_zone")
        minimum = 3 if self.target.startswith("9.1.0") else 2
        if witness is False or zone_ok is False:
            status = FAIL
        elif not isinstance(counts, list) or len(counts) != 2 or witness is not True or zone_ok is not True:
            status = UNKNOWN
        elif any(to_int(n) is None for n in counts):
            status = UNKNOWN
        else:
            status = PASS if all(to_int(n) >= minimum for n in counts) else FAIL
        self.add("VSAN-STRETCHED", "vSAN", name, status,
                 f"故障域主机数={text(counts)}；witness={text(witness)}；独立区域={text(zone_ok)}",
                 f"每个可用区至少 {minimum} 台主机，witness 在独立区域",
                 "核对故障域和 witness 区域；执行官方预检查。")

    def check_primary_profiles(self, clusters: list, vc: dict) -> None:
        primary = next((safe_dict(c) for c in clusters if text(safe_dict(c).get("id")) == text(vc.get("primary_cluster_id"))
                        and text(vc.get("primary_cluster_id"))), None)
        hosts = {text(safe_dict(h).get("id")): safe_dict(h) for h in safe_list(self.inventory.get("hosts"))}
        for profile in PROFILES:
            if primary is None:
                self.add("PRIMARY-SIZING", "规模", "管理域主集群", UNKNOWN, "主集群未知",
                         "按实际需部署的组件、存储类型和部署模式评估", "识别 vCenter 虚拟机及主集群。", profile=profile)
                continue
            count = len(primary["host_ids"]) if isinstance(primary.get("host_ids"), list) else None
            host_states = [text(hosts.get(text(h), {}).get("connection_state")).lower()
                           for h in safe_list(primary.get("host_ids"))]
            connected = sum(state == "connected" for state in host_states)
            states_known = count is not None and len(host_states) == count and all(
                state in {"connected", "disconnected", "notresponding"} for state in host_states)
            # Principal storage and which components need deployment cannot be inferred
            # from merely having a vSAN datastore mounted.
            storage = text(self.manual.get("principal_storage")).lower()
            new_components = as_bool(self.manual.get("new_management_components"))
            minimum = 4 if profile == "高可用部署" else (3 if storage == "vsan" else 2 if storage == "external" else None)
            if count is None or new_components is None or minimum is None or not states_known:
                status = UNKNOWN
            elif not new_components:
                status = NA
            else:
                status = PASS if connected >= minimum else FAIL
            self.add("PRIMARY-SIZING", "规模", text(primary.get("name")), status,
                     f"主机={text(count)}；已连接={connected if states_known else '未知'}；主存储={storage or '未知'}；需新部署组件={text(new_components)}",
                     "新部署组件：简单模式 vSAN 至少 3 台或外部存储至少 2 台；高可用至少 4 台",
                     "确认主存储和组件部署计划；容量仍需使用官方规划工具计算。", profile=profile)

    def check_network(self) -> None:
        switches = safe_list(self.inventory.get("switches"))
        if not switches:
            state = FAIL if self.inventory.get("switches_complete") is True else UNKNOWN
            self.add("VDS-PRESENT", "网络", "vCenter", state, "未发现 VDS", "vCenter 需要 VDS 8.0 或更高版本",
                     "核对 VDS 清单和权限。")
        else:
            self.add("VDS-PRESENT", "网络", "vCenter", PASS, f"发现 {len(switches)} 个 VDS", "vCenter 需要 VDS")
        for switch in switches:
            switch = safe_dict(switch)
            supported = at_least(switch.get("version"), (8, 0))
            self.add("VDS-VERSION", "网络", text(switch.get("name")) or "VDS",
                     UNKNOWN if supported is None else (PASS if supported else FAIL), switch.get("version"),
                     "VDS 8.0 或更高版本", "确认该 VDS 的用途及升级计划。")
        for h in safe_list(self.inventory.get("hosts")):
            h = safe_dict(h)
            name = text(h.get("name")) or "主机"
            adapters = h.get("vmkernel")
            if not isinstance(adapters, list):
                self.add("VMK-INVENTORY", "网络", name, UNKNOWN, "VMkernel 未采集", "检查全部 VMkernel 接口",
                         "检查主机网络读取权限。")
                continue
            vmotion_groups: dict[str, int] = {}
            for a in adapters:
                a = safe_dict(a)
                obj = f"{name}/{text(a.get('name'))}"
                kind = text(a.get("switch_kind")).lower()
                status = PASS if kind == "vds" else (FAIL if kind == "standard" else UNKNOWN)
                self.add("VMK-VDS", "网络", obj, status, kind or "未知", "VMkernel 使用 VDS",
                         "迁移适用 VMkernel 至 VDS；标准交换机可继续与 VDS 共存。")
                dhcp, tep = as_bool(a.get("dhcp")), as_bool(a.get("is_nsx_tep"))
                supplied_tep = safe_dict(safe_dict(self.manual.get("vmkernel_tep")).get(name)).get(text(a.get("name")))
                if supplied_tep is not None:
                    tep = supplied_tep if tep in (None, supplied_tep) else None
                if dhcp is False or (dhcp is True and tep is True):
                    status = PASS
                elif dhcp is True and (tep is False or a.get("management") is True or a.get("vmotion") is True):
                    status = FAIL
                else:
                    status = UNKNOWN
                self.add("VMK-DHCP", "网络", obj, status, f"DHCP={text(dhcp)}；NSX TEP={text(tep)}",
                         "静态 VMkernel；NSX Host TEP 可动态分配", "确认适配器用途并配置受支持的地址。")
                if a.get("vmotion") is True:
                    group = text(a.get("switch_id")) + "/" + text(a.get("portgroup"))
                    if group != "/" and text(a.get("portgroup")):
                        vmotion_groups[group] = vmotion_groups.get(group, 0) + 1
                    else:
                        vmotion_groups["未知"] = 1
            duplicate = [k for k, n in vmotion_groups.items() if n > 1]
            state = FAIL if duplicate else (UNKNOWN if "未知" in vmotion_groups else PASS)
            self.add("VMOTION-PORTGROUP", "网络", name, state, duplicate or vmotion_groups,
                     "同一主机的 vMotion 端口组不得有多个 VMkernel 适配器",
                     "检查同一主机上 vMotion 适配器与端口组的关联。")
        self.add("NETWORK-PLANNING", "网络", "DNS、NTP、地址及端口", UNKNOWN, "未从未来部署组件网络位置完整验证",
                 "规划并验证所需 DNS、IP、NTP 和 VMware 端口协议",
                 "使用规划工作簿、Ports and Protocols 和 Installer 预检查。", "https://ports.broadcom.com/")
        self.add("NETWORK-SWITCHES-AND-PORTS", "网络", "第三方交换机及自定义端口", UNKNOWN,
                 "未完整核验第三方交换机、自定义 vCenter 客户端端口和全部上联链路",
                 "按收敛配置要求核对交换机、端口及物理上联", "检查 Cisco 虚拟交换机、vCenter 端口和物理链路用途。")

    def run(self) -> dict:
        recognized = self.target in {"9.1.0.0", "9.1.1.0"}
        self.add("TARGET", "版本", "目标 VCF", PASS if recognized else UNKNOWN, self.target,
                 "已验证规则针对 9.1.0.0 和 9.1.1.0 GA", "其他补丁构建须重新核对版本矩阵。", INTEROP)
        self.check_versions()
        self.check_components()
        self.check_vcenter()
        self.check_clusters()
        self.check_network()
        for rule, label, source in (
            ("LICENSE", "VCF 授权及许可服务器", SCENARIO),
            ("CAPACITY", "CPU、内存和存储容量规划", "https://configmax.broadcom.com/"),
            ("INTEROP", "组件和补丁互操作性", INTEROP),
            ("INSTALLER", "VCF Installer 官方预检查", SCENARIO),
        ):
            self.add(rule, "人工核验", label, UNKNOWN, "未核验", "完成官方规划和预检查",
                     "按官方文档确认并记录结果。", source)
        return build_report(self.results, self.target, self.inventory)


def build_report(results: list[dict], target: str, inventory: dict) -> dict:
    def overall(rows: list[dict]) -> str:
        statuses = {r.get("status") for r in rows}
        if FAIL in statuses:
            return "不满足：存在阻断项"
        if UNKNOWN in statuses:
            return "待确认：存在未核验项"
        if WARN in statuses:
            return "有风险：存在警告"
        return "初步满足：仍需官方预检查"
    summaries = {}
    for profile in PROFILES:
        rows = [r for r in results if r.get("profile") in ("共同", profile)]
        summaries[profile] = overall(rows)
    return {
        "metadata": {"目标版本": target,
                     "vCenter": text(safe_dict(inventory.get("vcenter")).get("name")),
                     "检查时间(UTC)": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                     "规则依据": "Broadcom VCF 9.1 文档；规则快照 2026-11-02",
                     "说明": "仅供收敛准备评估，最终以官方预检查和最新支持矩阵为准。"},
        "summary": {**summaries, "状态计数": dict(Counter(r.get("status", UNKNOWN) for r in results))},
        "results": results,
    }


def evaluate(inventory: dict, manual: dict, target: str, hardware: list | None = None) -> dict:
    engine = Evaluator(inventory, manual, target)
    report = engine.run()
    if hardware is not None:
        report = build_report(report["results"] + hardware, target, inventory)
    return report


def main() -> None:
    parser = argparse.ArgumentParser(description="Evaluate a read-only vSphere inventory for VCF convergence.")
    parser.add_argument("--inventory", required=True)
    parser.add_argument("--manual")
    parser.add_argument("--target", required=True)
    parser.add_argument("--hardware")
    parser.add_argument("--output", required=True)
    args = parser.parse_args()
    inventory = json.loads(Path(args.inventory).read_text(encoding="utf-8-sig"))
    manual = json.loads(Path(args.manual).read_text(encoding="utf-8-sig")) if args.manual else {}
    hardware = json.loads(Path(args.hardware).read_text(encoding="utf-8-sig")) if args.hardware else None
    report = evaluate(inventory, manual, args.target, hardware)
    output = Path(args.output)
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")


if __name__ == "__main__":
    main()
