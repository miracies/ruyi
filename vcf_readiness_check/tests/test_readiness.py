import copy
import json
import sys
import tempfile
import unittest
from pathlib import Path

from openpyxl import load_workbook

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import hardware
import readiness
import write_report


def inventory():
    return {
        "vcenter": {"name": "vc.example.test", "version": "8.0.3", "build": "25413364",
                    "primary_cluster_id": "domain-c1", "vm_name": "vcenter", "elm_enabled": False,
                    "vcha_enabled": False, "sddc_registered": False},
        "hosts": [
            {"id": f"host-{i}", "name": f"esx{i}", "version": "8.0.3", "build": "25429389",
             "connection_state": "Connected", "parent_type": "ClusterComputeResource",
             "vmkernel": [{"name": "vmk0", "switch_kind": "vds", "switch_id": "dvs-1", "portgroup": "pg-mgmt",
                           "dhcp": False, "is_nsx_tep": None, "management": True, "vmotion": False},
                          {"name": "vmk1", "switch_kind": "vds", "switch_id": "dvs-1", "portgroup": "pg-vmotion",
                           "dhcp": False, "is_nsx_tep": None, "management": False, "vmotion": True}],
             "hardware": {"vendor": "ACME", "model": "Server X", "cpu": "CPU-X", "components": []}}
            for i in range(1, 5)
        ],
        "clusters": [{"id": "domain-c1", "name": "Primary", "host_ids": [f"host-{i}" for i in range(1, 5)],
                      "drs_enabled": True, "drs_automation": "fullyAutomated", "lifecycle_image": True,
                      "vsan": {"enabled": False, "stretched": False}}],
        "switches": [{"name": "dvSwitch", "version": "8.0.0"}], "switches_complete": True,
        "datastores": [{"name": "shared", "mounts": [{"host_id": f"host-{i}", "accessible": True,
                                                        "mounted": True, "access_mode": "readWrite"} for i in range(1, 5)]}],
        "nsx": {"queried": True, "server": "nsx.example.test", "version": "4.2.4.0.0.25410638", "vc_registered": True},
        "certificate_validation": True,
    }


def manual():
    return {"aria_operations": {"present": True, "version": "8.18.6"},
            "aria_automation": {"present": True, "version": "8.18.1"},
            "principal_storage": "external", "new_management_components": True}


def find(report, rule, obj=None, profile=None):
    matches = [r for r in report["results"] if r["id"] == rule and
               (obj is None or r["object"] == obj) and (profile is None or r["profile"] == profile)]
    if len(matches) != 1:
        raise AssertionError(f"Expected one result for {rule}/{obj}/{profile}, got {len(matches)}")
    return matches[0]


class ReadinessTests(unittest.TestCase):
    def test_back_in_time_is_specific_to_target_and_build(self):
        env = inventory()
        for target, expected in [("9.1.0.0", readiness.FAIL), ("9.1.1.0", readiness.PASS)]:
            report = readiness.evaluate(env, manual(), target)
            self.assertEqual(find(report, "VERSION-PATH", "vc.example.test")["status"], expected)
            self.assertEqual(find(report, "VERSION-PATH", "esx1")["status"], expected)
            self.assertEqual(find(report, "NSX-PATH")["status"], expected)
        env["hosts"][0]["build"] = "25595708"
        self.assertEqual(find(readiness.evaluate(env, manual(), "9.1.0.0"), "VERSION-PATH", "esx1")["status"], readiness.FAIL)
        env["hosts"][0]["build"] = "99999999"
        self.assertEqual(find(readiness.evaluate(env, manual(), "9.1.1.0"), "VERSION-PATH", "esx1")["status"], readiness.UNKNOWN)

    def test_aria_minimum_differs_by_target(self):
        facts = manual()
        facts["aria_operations"]["version"] = "8.18.5"
        self.assertEqual(find(readiness.evaluate(inventory(), facts, "9.1.0.0"), "ARIA_OPERATIONS")["status"], readiness.PASS)
        self.assertEqual(find(readiness.evaluate(inventory(), facts, "9.1.1.0"), "ARIA_OPERATIONS")["status"], readiness.FAIL)
        facts["aria_automation"]["version"] = None
        self.assertEqual(find(readiness.evaluate(inventory(), facts, "9.1.1.0"), "ARIA_AUTOMATION")["status"], readiness.UNKNOWN)

    def test_nsx_absent_unknown_and_conflicts(self):
        env = inventory()
        env["nsx"] = {"queried": True, "version": None, "vc_registered": None}
        report = readiness.evaluate(env, manual(), "9.1.1.0")
        self.assertEqual(find(report, "NSX-REGISTRATION")["status"], readiness.UNKNOWN)
        self.assertEqual(find(report, "NSX-CONNECTION")["status"], readiness.UNKNOWN)
        facts = manual() | {"nsx_registered": False}
        report = readiness.evaluate(env, facts, "9.1.1.0")
        self.assertEqual(find(report, "VC-NO-NSX")["status"], readiness.FAIL)
        env["nsx"]["vc_registered"] = True
        report = readiness.evaluate(env, facts, "9.1.1.0")
        self.assertEqual(find(report, "NSX-REGISTRATION")["status"], readiness.UNKNOWN)
        self.assertIn("冲突", find(report, "NSX-REGISTRATION")["observed"])

    def test_nsx_multiple_uses_complete_attestation_and_reports_conflicts(self):
        env = inventory()
        env["nsx"] = {"queried": False, "vc_registered": None}
        report = readiness.evaluate(env, {}, "9.1.1.0")
        self.assertEqual(find(report, "NSX-MULTIPLE")["status"], readiness.UNKNOWN)
        self.assertIn("未查询", find(report, "NSX-MULTIPLE")["observed"])

        # A failed query or a single unassociated manager cannot establish that
        # the vCenter has no other NSX registrations.
        for nsx in ({"queried": True, "vc_registered": None},
                    {"queried": True, "vc_registered": False, "version": "4.2.4"}):
            env["nsx"] = nsx
            report = readiness.evaluate(env, {}, "9.1.1.0")
            self.assertEqual(find(report, "NSX-MULTIPLE")["status"], readiness.UNKNOWN)
            self.assertEqual(find(report, "NSX-REGISTRATION")["status"], readiness.UNKNOWN)

        env["nsx"] = {"queried": True, "vc_registered": True, "version": "4.2.4.0.0.25410638"}
        report = readiness.evaluate(env, {}, "9.1.1.0")
        self.assertEqual(find(report, "NSX-MULTIPLE")["status"], readiness.UNKNOWN)
        self.assertEqual(find(report, "NSX-REGISTRATION")["status"], readiness.PASS)
        self.assertEqual(find(report, "NSX-VERSION")["status"], readiness.PASS)
        for count, expected in ((1, readiness.PASS), (2, readiness.FAIL), (3, readiness.FAIL)):
            report = readiness.evaluate(env, {"nsx_deployment_count": count}, "9.1.1.0")
            self.assertEqual(find(report, "NSX-MULTIPLE")["status"], expected)
            self.assertIn(str(count), find(report, "NSX-MULTIPLE")["observed"])

        for facts in ({"nsx_registered": False}, {"nsx_deployment_count": 0},
                      {"nsx_registered": True, "nsx_deployment_count": 0}):
            report = readiness.evaluate(env, facts, "9.1.1.0")
            self.assertEqual(find(report, "NSX-MULTIPLE")["status"], readiness.UNKNOWN)
            self.assertEqual(find(report, "NSX-REGISTRATION")["status"], readiness.UNKNOWN)
            self.assertIn("冲突", find(report, "NSX-MULTIPLE")["observed"])
            self.assertEqual(find(report, "VC-NO-NSX")["status"], readiness.UNKNOWN)

        env["nsx"] = {"queried": False, "vc_registered": None}
        for facts in ({"nsx_registered": False}, {"nsx_deployment_count": 0}):
            report = readiness.evaluate(env, facts, "9.1.1.0")
            self.assertEqual(find(report, "NSX-MULTIPLE")["status"], readiness.PASS)
            self.assertEqual(find(report, "VC-NO-NSX")["status"], readiness.FAIL)
        report = readiness.evaluate(env, {"nsx_registered": True}, "9.1.1.0")
        self.assertEqual(find(report, "NSX-MULTIPLE")["status"], readiness.UNKNOWN)
        report = readiness.evaluate(env, {"nsx_registered": False, "nsx_deployment_count": 1}, "9.1.1.0")
        self.assertEqual(find(report, "NSX-MULTIPLE")["status"], readiness.UNKNOWN)
        self.assertEqual(find(report, "NSX-REGISTRATION")["status"], readiness.UNKNOWN)
        for invalid in (True, -1, 1.5, "1"):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                readiness.evaluate(env, {"nsx_deployment_count": invalid}, "9.1.1.0")

    def test_unassociated_nsx_version_does_not_certify_registered_nsx(self):
        env = inventory()
        env["nsx"] = {"queried": True, "vc_registered": None, "version": "4.2.4.0.0.25410638"}
        facts = {"nsx_registered": True, "nsx_deployment_count": 1}
        report = readiness.evaluate(env, facts, "9.1.1.0")
        self.assertEqual(find(report, "NSX-MULTIPLE")["status"], readiness.PASS)
        self.assertEqual(find(report, "NSX-VERSION")["status"], readiness.UNKNOWN)
        facts["nsx_version"] = "4.2.4.0.0.25410638"
        self.assertEqual(find(readiness.evaluate(env, facts, "9.1.1.0"), "NSX-VERSION")["status"], readiness.PASS)

    def test_pass_results_explain_scope_and_do_not_hide_failed_checks(self):
        env = inventory()
        env["clusters"][0]["vsan"] = {"enabled": True, "stretched": False}
        report = readiness.evaluate(env, manual(), "9.1.0.0")
        vc = find(report, "VC-VERSION")
        self.assertEqual(vc["status"], readiness.PASS)
        self.assertIn("仅检查最低版本", vc["expected"])
        self.assertIn("升级路径", vc["recommendation"])
        self.assertEqual(find(report, "VERSION-PATH", "vc.example.test")["status"], readiness.FAIL)
        shared = find(report, "SHARED-STORAGE")
        self.assertEqual(shared["status"], readiness.PASS)
        self.assertIn("共享挂载", shared["expected"])
        self.assertIn("硬件兼容", shared["recommendation"])
        self.assertIn("容量", shared["recommendation"])
        topology = find(report, "VSAN-TOPOLOGY")
        self.assertEqual(topology["status"], readiness.PASS)
        self.assertIn("非", topology["observed"])
        self.assertIn("硬件兼容", topology["recommendation"])
        vmk = find(report, "VMK-VDS", "esx1/vmk0")
        self.assertEqual(vmk["status"], readiness.PASS)
        self.assertIn("仅确认", vmk["recommendation"])
        self.assertIn("通过仅表示", report["metadata"]["单项状态说明"])
        self.assertTrue(report["summary"]["简单部署"].startswith("不满足"))

        # Cached datastore mount flags cannot prove access on a disconnected host.
        env["hosts"][0]["connection_state"] = "Disconnected"
        report = readiness.evaluate(env, manual(), "9.1.1.0")
        self.assertEqual(find(report, "SHARED-STORAGE")["status"], readiness.UNKNOWN)

    def test_vcenter_flags_single_host_and_drs(self):
        env = inventory()
        env["vcenter"].update(elm_enabled=True, vcha_enabled=True)
        env["clusters"][0]["drs_automation"] = "manual"
        env["clusters"].append({"name": "Secondary", "id": "domain-c2", "host_ids": ["host-5"],
                                "drs_enabled": False, "lifecycle_image": False, "vsan": {"enabled": False}})
        report = readiness.evaluate(env, manual(), "9.1.1.0")
        for rule in ("ELM", "VCHA"):
            self.assertEqual(find(report, rule)["status"], readiness.FAIL)
        self.assertEqual(find(report, "DRS", "Primary")["status"], readiness.FAIL)
        self.assertEqual(find(report, "DRS", "Secondary")["status"], readiness.NA)
        self.assertEqual(find(report, "VLCM", "Secondary")["status"], readiness.NA)

    def test_shared_storage_requires_all_connected_hosts_and_writable_mounts(self):
        env = inventory()
        report = readiness.evaluate(env, manual(), "9.1.1.0")
        self.assertEqual(find(report, "SHARED-STORAGE")["status"], readiness.PASS)
        env["datastores"][0]["mounts"][0]["access_mode"] = "readOnly"
        self.assertEqual(find(readiness.evaluate(env, manual(), "9.1.1.0"), "SHARED-STORAGE")["status"], readiness.FAIL)
        env["hosts"][0]["connection_state"] = "Disconnected"
        self.assertEqual(find(readiness.evaluate(env, manual(), "9.1.1.0"), "SHARED-STORAGE")["status"], readiness.UNKNOWN)
        self.assertEqual(find(readiness.evaluate(env, manual(), "9.1.1.0"), "PRIMARY-SIZING", profile="高可用部署")["status"], readiness.FAIL)
        env["datastores"] = []
        self.assertEqual(find(readiness.evaluate(env, manual(), "9.1.1.0"), "SHARED-STORAGE")["status"], readiness.UNKNOWN)

    def test_vmotion_count_is_per_host_and_tep_exception_is_explicit(self):
        env = inventory()
        report = readiness.evaluate(env, manual(), "9.1.1.0")
        self.assertEqual(find(report, "VMOTION-PORTGROUP", "esx1")["status"], readiness.PASS)
        duplicate = copy.deepcopy(env["hosts"][0]["vmkernel"][1])
        duplicate["name"] = "vmk2"
        env["hosts"][0]["vmkernel"].append(duplicate)
        env["hosts"][1]["vmkernel"].append({"name": "vmk2", "switch_kind": "vds", "dhcp": True,
                                             "management": False, "vmotion": False})
        report = readiness.evaluate(env, manual(), "9.1.1.0")
        self.assertEqual(find(report, "VMOTION-PORTGROUP", "esx1")["status"], readiness.FAIL)
        self.assertEqual(find(report, "VMK-DHCP", "esx2/vmk2")["status"], readiness.UNKNOWN)
        facts = manual() | {"vmkernel_tep": {"esx2": {"vmk2": True}}}
        report = readiness.evaluate(env, facts, "9.1.1.0")
        self.assertEqual(find(report, "VMK-DHCP", "esx2/vmk2")["status"], readiness.PASS)

    def test_vsan_stretched_rules_and_robo_are_not_conflated(self):
        env = inventory()
        cluster = env["clusters"][0]
        cluster["vsan"] = {"enabled": True, "stretched": True, "witness_present": True,
                           "witness_separate_zone": True, "fault_domain_host_counts": [2, 2]}
        self.assertEqual(find(readiness.evaluate(env, manual(), "9.1.0.0"), "VSAN-STRETCHED")["status"], readiness.FAIL)
        self.assertEqual(find(readiness.evaluate(env, manual(), "9.1.1.0"), "VSAN-STRETCHED")["status"], readiness.PASS)
        cluster["host_ids"] = ["host-1", "host-2"]
        cluster["vsan"].update(admission_cpu_percent=50, admission_memory_percent=50)
        self.assertEqual(find(readiness.evaluate(env, manual(), "9.1.1.0"), "VSAN-ROBO")["status"], readiness.UNKNOWN)
        cluster["vsan"]["admission_cpu_percent"] = 25
        self.assertEqual(find(readiness.evaluate(env, manual(), "9.1.1.0"), "VSAN-ROBO")["status"], readiness.FAIL)

    def test_manual_inputs_validate_and_profile_summary_has_correct_precedence(self):
        with self.assertRaises(ValueError):
            readiness.evaluate(inventory(), {"password": "secret"}, "9.1.1.0")
        rows = [{"profile": "共同", "status": readiness.UNKNOWN}, {"profile": "简单部署", "status": readiness.FAIL},
                {"profile": "高可用部署", "status": readiness.WARN}]
        summary = readiness.build_report(rows, "9.1.1.0", inventory())["summary"]
        self.assertTrue(summary["简单部署"].startswith("不满足"))
        self.assertTrue(summary["高可用部署"].startswith("待确认"))


class FakeHcl:
    def __init__(self, firmware="1.2", n=1, note="", ids=None):
        self.firmware, self.n, self.note = firmware, n, note
        self.ids = ids or ["8086", "1234", "1234", "5678"]
        self.queries = []

    def view_results(self, program, filters, **kwargs):
        self.queries.append((program, filters))
        return {"data": {"fieldValues": [{"uuid": str(i), "model": [{"name": "Server X"}]} for i in range(self.n)]}}

    def view_details(self, program, product):
        return {"model": [{"displayKey": k, "fieldValues": [v]} for k, v in zip(("vid", "did", "svid", "ssid"), self.ids)],
                "certs": [{"release": "ESXi 9.1", "driverName": "ixgben", "driverVersion": "1.0",
                           "firmwareVersion": self.firmware, "notes": self.note}]}


class HardwareTests(unittest.TestCase):
    def test_target_release_exact_certification_and_no_newer_version_assumption(self):
        env = inventory()
        env["hosts"] = env["hosts"][:1]
        env["hosts"][0]["hardware"]["components"] = [{"name": "NIC", "vid": "8086", "did": "1234", "svid": "1234",
                                                        "ssid": "5678", "driver": "ixgben", "driver_version": "1.0", "firmware": "1.2"}]
        fake = FakeHcl()
        results = hardware.assess(env, "9.1.1.0", fake)
        self.assertEqual(next(r for r in results if r["id"] == "HCL-IO")["status"], readiness.PASS)
        self.assertTrue(any(f["filterValues"] == ["ESXi 9.1"] for _, fs in fake.queries for f in fs))
        self.assertEqual(next(r for r in results if r["id"] == "HCL-SERVER")["status"], readiness.UNKNOWN)
        env["hosts"][0]["hardware"]["components"][0]["firmware"] = "2.0"
        results = hardware.assess(env, "9.1.1.0", FakeHcl())
        self.assertEqual(next(r for r in results if r["id"] == "HCL-IO")["status"], readiness.UNKNOWN)
        env["hosts"][0]["hardware"]["components"][0]["firmware"] = "1.2"
        for fake in (FakeHcl(note="Requires a specific OEM image"), FakeHcl(ids=["8086", "9999", "1234", "5678"])):
            results = hardware.assess(env, "9.1.1.0", fake)
            self.assertEqual(next(r for r in results if r["id"] == "HCL-IO")["status"], readiness.UNKNOWN)
        env["hosts"][0]["hardware"]["components"][0]["firmware"] = ""
        results = hardware.assess(env, "9.1.1.0", FakeHcl())
        self.assertEqual(next(r for r in results if r["id"] == "HCL-IO")["status"], readiness.UNKNOWN)

    def test_hcl_ambiguous_or_unavailable_is_unknown(self):
        env = inventory()
        env["hosts"] = env["hosts"][:1]
        env["hosts"][0]["hardware"]["components"] = [{"name": "NIC", "vid": "8086", "did": "1234", "svid": "1234", "ssid": "5678",
                                                        "driver": "ixgben", "driver_version": "1.0", "firmware": "1.2"}]
        for results in (hardware.assess(env, "9.1.1.0", FakeHcl(n=2)), hardware.assess(env, "9.1.1.0", offline=True)):
            self.assertEqual(next(r for r in results if r["id"] == "HCL-IO")["status"], readiness.UNKNOWN)


class WorkbookTests(unittest.TestCase):
    def test_excel_preserves_results_links_and_escapes_formulas(self):
        report = {"metadata": {"恶意键": "=1+1"}, "summary": {"状态": "待确认"},
                  "results": [{"id": "+bad", "category": "网络", "object": "  =evil()", "profile": "共同",
                               "status": "待确认", "observed": "@bad", "expected": "ok", "recommendation": "-bad",
                               "source": "https://example.com/a"},
                              {"id": "ok", "source": "javascript:alert(1)"}]}
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "new" / "report.xlsx"
            write_report.write_workbook(report, path)
            wb = load_workbook(path, data_only=False)
            self.assertEqual(wb.sheetnames, ["检查汇总", "检查明细"])
            sheet = wb["检查明细"]
            self.assertEqual(sheet.max_row, 3)
            for coord in ("A2", "C2", "F2", "H2"):
                self.assertNotEqual(sheet[coord].data_type, "f")
                self.assertTrue(sheet[coord].value.startswith("'"))
            self.assertEqual(sheet["I2"].hyperlink.target, "https://example.com/a")
            self.assertEqual(sheet["I2"].value, "查看依据")
            self.assertIsNone(sheet["I3"].hyperlink)
            self.assertEqual(wb["检查汇总"]["B2"].data_type, "s")

    def test_workbook_exposes_single_check_scope_and_nsx_evidence(self):
        report = readiness.evaluate(inventory(), {"nsx_deployment_count": 1}, "9.1.1.0")
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "report.xlsx"
            write_report.write_workbook(report, path)
            wb = load_workbook(path, data_only=False)
            overview, detail = wb["检查汇总"], wb["检查明细"]
            self.assertEqual(detail["E1"].value, "单项状态")
            overview_values = {row[0].value: row[1].value for row in overview.iter_rows(min_row=2)}
            self.assertEqual(overview_values["单项状态说明"], report["metadata"]["单项状态说明"])
            rows = {row[0].value: row for row in detail.iter_rows(min_row=2)}
            for rule in ("NSX-MULTIPLE", "VC-VERSION", "SHARED-STORAGE"):
                result = find(report, rule)
                row = rows[rule]
                self.assertEqual(row[4].value, result["status"])
                self.assertEqual(row[5].value, result["observed"])
                self.assertEqual(row[6].value, result["expected"])
                self.assertEqual(row[7].value, result["recommendation"])
                self.assertEqual(row[8].hyperlink.target, result["source"])


if __name__ == "__main__":
    unittest.main()
