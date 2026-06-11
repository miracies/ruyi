from __future__ import annotations

import argparse
import csv
import getpass
import html
import ssl
import urllib.error
import urllib.request
from http.cookiejar import CookieJar
from pathlib import Path
from typing import Any
from xml.etree import ElementTree as ET

r"""
Generate a standard compatibility-check input workbook from vCenter.

Example:
  python scripts/vcenter_collect_standard_template.py ^
    --vc 172.16.1.10 ^
    --username administrator@vsphere.local ^
    --output D:\VMware\Project\vivo\compat_input_from_vc.xlsx

The script talks to vCenter SOAP APIs directly, so it does not require pyvmomi.
It intentionally ignores self-signed certificate errors unless --verify-ssl is set.

vCenter inventory APIs expose host model, BIOS, CPU, ESXi version, PCI IDs, and
adapter driver names consistently. Firmware version and driver version are not
present on every vSphere/adapter combination; missing values are left blank in
the standard template for manual completion or a later enrichment step.
"""

try:
    from compat_check_tool import STANDARD_HEADERS
except Exception:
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


SOAP_NS = "urn:vim25"
XSI_NS = "http://www.w3.org/2001/XMLSchema-instance"


def local_name(tag: str) -> str:
    if "}" in tag:
        return tag.rsplit("}", 1)[1]
    return tag.split(":", 1)[-1]


def direct_child(element: ET.Element, name: str) -> ET.Element | None:
    for child in list(element):
        if local_name(child.tag) == name:
            return child
    return None


def direct_children(element: ET.Element, name: str) -> list[ET.Element]:
    return [child for child in list(element) if local_name(child.tag) == name]


def text_value(element: ET.Element | None) -> str:
    if element is None or element.text is None:
        return ""
    return element.text.strip()


def xml_escape(value: str) -> str:
    return html.escape(str(value or ""), quote=True)


def is_moref(element: ET.Element) -> bool:
    return "type" in element.attrib and not list(element)


def parse_value(element: ET.Element) -> Any:
    if is_moref(element):
        return {"_type": element.attrib.get("type", ""), "_value": text_value(element)}

    children = list(element)
    if not children:
        return text_value(element)

    # vSphere arrays are usually represented as repeated typed child elements.
    if len(children) > 1 and len({local_name(child.tag) for child in children}) == 1:
        return [parse_object(child) for child in children]

    # Some arrays have a wrapper val element with typed children.
    if local_name(element.tag) == "val" and all(list(child) for child in children):
        return [parse_object(child) for child in children]

    return parse_object(element)


def parse_object(element: ET.Element) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for child in list(element):
        name = local_name(child.tag)
        value = parse_value(child)
        if name in result:
            if not isinstance(result[name], list):
                result[name] = [result[name]]
            result[name].append(value)
        else:
            result[name] = value
    return result


def as_list(value: Any) -> list[Any]:
    if value is None or value == "":
        return []
    if isinstance(value, list):
        return value
    return [value]


def as_text(value: Any) -> str:
    if isinstance(value, dict):
        return str(value.get("_value") or "")
    if value is None:
        return ""
    return str(value).strip()


def hex4(value: Any) -> str:
    text = as_text(value).strip().lower()
    if not text:
        return ""
    text = text.replace("0x", "")
    try:
        return f"{int(text, 16 if any(ch in text for ch in 'abcdef') else 10):04x}"
    except ValueError:
        clean = "".join(ch for ch in text if ch in "0123456789abcdef")
        return clean[-4:].zfill(4) if clean else ""


def normalize_pci_id(value: Any) -> str:
    return as_text(value).strip().lower()


def normalize_esxi_version(version: str, build: str = "") -> str:
    version = (version or "").strip()
    build = (build or "").strip()
    if build and build not in version:
        return f"{version}-{build}"
    return version


def normalize_device_type(raw: str, model: str = "", driver: str = "") -> str:
    value = " ".join([raw or "", model or "", driver or ""]).lower()
    if "fibre" in value or "fiber" in value or "fc " in f" {value} " or "lpfc" in value or "qlnativefc" in value:
        return "fc"
    if "raid" in value or "smart array" in value or "megaraid" in value or "nhpsa" in value or "smartpqi" in value:
        return "raid"
    if "sas" in value or "hba" in value or "lsi" in value or "vmhba" in value:
        return "sas"
    if "ethernet" in value or "network" in value or "vmnic" in value or "bnxt" in value or "ntg3" in value or "i40" in value:
        return "network"
    return raw or "unknown"


class VimSoapClient:
    def __init__(
        self,
        host: str,
        username: str,
        password: str,
        port: int = 443,
        verify_ssl: bool = False,
        timeout: int = 60,
        soap_api_version: str = "auto",
    ):
        self.host = host
        self.username = username
        self.password = password
        self.url = f"https://{host}:{port}/sdk"
        self.versions_url = f"https://{host}:{port}/sdk/vimServiceVersions.xml"
        self.timeout = timeout
        context = ssl.create_default_context() if verify_ssl else ssl._create_unverified_context()
        self.opener = urllib.request.build_opener(
            urllib.request.HTTPCookieProcessor(CookieJar()),
            urllib.request.HTTPSHandler(context=context),
        )
        self.soap_action = self.resolve_soap_action(soap_api_version)
        self.service: dict[str, dict[str, str]] = {}

    def resolve_soap_action(self, soap_api_version: str) -> str:
        value = (soap_api_version or "auto").strip()
        if value.lower() != "auto":
            return f"urn:vim25/{value}" if not value.startswith("urn:") else value

        request = urllib.request.Request(self.versions_url, method="GET")
        try:
            with self.opener.open(request, timeout=self.timeout) as response:
                root = ET.fromstring(response.read())
        except Exception:
            return "urn:vim25"

        for namespace in [el for el in root.iter() if local_name(el.tag) == "namespace"]:
            name = text_value(direct_child(namespace, "name"))
            version = text_value(direct_child(namespace, "version"))
            if name == "urn:vim25" and version:
                return f"urn:vim25/{version}"
        return "urn:vim25"

    def call(self, body: str) -> ET.Element:
        envelope = f"""<?xml version="1.0" encoding="UTF-8"?>
<soapenv:Envelope xmlns:soapenv="http://schemas.xmlsoap.org/soap/envelope/" xmlns:xsi="{XSI_NS}">
  <soapenv:Body>
{body}
  </soapenv:Body>
</soapenv:Envelope>"""
        request = urllib.request.Request(
            self.url,
            data=envelope.encode("utf-8"),
            headers={
                "Content-Type": "text/xml; charset=utf-8",
                "SOAPAction": f'"{self.soap_action}"',
            },
            method="POST",
        )
        try:
            with self.opener.open(request, timeout=self.timeout) as response:
                return ET.fromstring(response.read())
        except urllib.error.HTTPError as exc:
            payload = exc.read().decode("utf-8", errors="replace")
            raise RuntimeError(f"vCenter SOAP request failed: HTTP {exc.code}\n{payload}") from exc

    def retrieve_service_content(self) -> None:
        root = self.call(
            f"""<RetrieveServiceContent xmlns="{SOAP_NS}">
    <_this type="ServiceInstance">ServiceInstance</_this>
  </RetrieveServiceContent>"""
        )
        returnval = next((el for el in root.iter() if local_name(el.tag) == "returnval"), None)
        if returnval is None:
            raise RuntimeError("Could not read vCenter ServiceContent.")
        content: dict[str, dict[str, str]] = {}
        for child in list(returnval):
            if "type" in child.attrib:
                content[local_name(child.tag)] = {"type": child.attrib.get("type", ""), "value": text_value(child)}
        self.service = content

    def login(self) -> None:
        session_manager = self.service["sessionManager"]
        self.call(
            f"""<Login xmlns="{SOAP_NS}">
    <_this type="{xml_escape(session_manager['type'])}">{xml_escape(session_manager['value'])}</_this>
    <userName>{xml_escape(self.username)}</userName>
    <password>{xml_escape(self.password)}</password>
  </Login>"""
        )

    def logout(self) -> None:
        session_manager = self.service.get("sessionManager")
        if not session_manager:
            return
        try:
            self.call(
                f"""<Logout xmlns="{SOAP_NS}">
    <_this type="{xml_escape(session_manager['type'])}">{xml_escape(session_manager['value'])}</_this>
  </Logout>"""
            )
        except Exception:
            pass

    def create_host_view(self) -> dict[str, str]:
        view_manager = self.service["viewManager"]
        root_folder = self.service["rootFolder"]
        root = self.call(
            f"""<CreateContainerView xmlns="{SOAP_NS}">
    <_this type="{xml_escape(view_manager['type'])}">{xml_escape(view_manager['value'])}</_this>
    <container type="{xml_escape(root_folder['type'])}">{xml_escape(root_folder['value'])}</container>
    <type>HostSystem</type>
    <recursive>true</recursive>
  </CreateContainerView>"""
        )
        returnval = next((el for el in root.iter() if local_name(el.tag) == "returnval"), None)
        if returnval is None:
            raise RuntimeError("Could not create HostSystem container view.")
        return {"type": returnval.attrib.get("type", "ContainerView"), "value": text_value(returnval)}

    def destroy_view(self, view: dict[str, str]) -> None:
        try:
            self.call(
                f"""<DestroyView xmlns="{SOAP_NS}">
    <_this type="{xml_escape(view['type'])}">{xml_escape(view['value'])}</_this>
  </DestroyView>"""
            )
        except Exception:
            pass

    def retrieve_hosts(self, view: dict[str, str]) -> list[dict[str, Any]]:
        properties = [
            "name",
            "parent",
            "summary.config.product.version",
            "summary.config.product.build",
            "hardware.systemInfo.model",
            "hardware.biosInfo.biosVersion",
            "hardware.cpuPkg",
            "config.pciDevice",
            "config.network.pnic",
            "config.storageDevice.hostBusAdapter",
        ]
        prop_xml = "\n".join(f"      <pathSet>{xml_escape(path)}</pathSet>" for path in properties)
        property_collector = self.service["propertyCollector"]
        root = self.call(
            f"""<RetrievePropertiesEx xmlns="{SOAP_NS}">
    <_this type="{xml_escape(property_collector['type'])}">{xml_escape(property_collector['value'])}</_this>
    <specSet>
      <propSet>
        <type>HostSystem</type>
{prop_xml}
      </propSet>
      <objectSet>
        <obj type="{xml_escape(view['type'])}">{xml_escape(view['value'])}</obj>
        <skip>true</skip>
        <selectSet xsi:type="TraversalSpec">
          <name>view</name>
          <type>ContainerView</type>
          <path>view</path>
          <skip>false</skip>
        </selectSet>
      </objectSet>
    </specSet>
    <options/>
  </RetrievePropertiesEx>"""
        )
        return self._parse_property_objects(root)

    def retrieve_names(self, refs: list[dict[str, str]]) -> dict[str, str]:
        refs = [ref for ref in refs if ref.get("type") and ref.get("value")]
        if not refs:
            return {}
        property_collector = self.service["propertyCollector"]
        type_blocks = []
        for ref_type in sorted({ref["type"] for ref in refs}):
            type_blocks.append(
                f"""      <propSet>
        <type>{xml_escape(ref_type)}</type>
        <pathSet>name</pathSet>
      </propSet>"""
            )
        object_blocks = []
        for ref in refs:
            object_blocks.append(
                f"""      <objectSet>
        <obj type="{xml_escape(ref['type'])}">{xml_escape(ref['value'])}</obj>
        <skip>false</skip>
      </objectSet>"""
            )
        root = self.call(
            f"""<RetrievePropertiesEx xmlns="{SOAP_NS}">
    <_this type="{xml_escape(property_collector['type'])}">{xml_escape(property_collector['value'])}</_this>
    <specSet>
{chr(10).join(type_blocks)}
{chr(10).join(object_blocks)}
    </specSet>
    <options/>
  </RetrievePropertiesEx>"""
        )
        names: dict[str, str] = {}
        for obj in self._parse_property_objects(root):
            ref = obj.get("_ref", {})
            key = f"{ref.get('type')}:{ref.get('value')}"
            names[key] = as_text(obj.get("name"))
        return names

    def _parse_property_objects(self, root: ET.Element) -> list[dict[str, Any]]:
        results: list[dict[str, Any]] = []
        for object_el in [el for el in root.iter() if local_name(el.tag) == "objects"]:
            parsed: dict[str, Any] = {}
            obj_el = direct_child(object_el, "obj")
            if obj_el is not None:
                parsed["_ref"] = {"type": obj_el.attrib.get("type", ""), "value": text_value(obj_el)}
            for prop in direct_children(object_el, "propSet"):
                name = text_value(direct_child(prop, "name"))
                val = direct_child(prop, "val")
                parsed[name] = parse_value(val) if val is not None else ""
            results.append(parsed)
        return results


def host_base_record(host_obj: dict[str, Any], cluster_names: dict[str, str]) -> dict[str, str]:
    parent = host_obj.get("parent")
    parent_key = ""
    if isinstance(parent, dict):
        parent_key = f"{parent.get('_type')}:{parent.get('_value')}"
    cpu_model = ""
    for cpu in as_list(host_obj.get("hardware.cpuPkg")):
        if isinstance(cpu, dict):
            cpu_model = as_text(cpu.get("description")) or as_text(cpu.get("vendor"))
            if cpu_model:
                break
    esxi = normalize_esxi_version(
        as_text(host_obj.get("summary.config.product.version")),
        as_text(host_obj.get("summary.config.product.build")),
    )
    return {
        "host_name": as_text(host_obj.get("name")),
        "cluster": cluster_names.get(parent_key, parent_key),
        "server_model": as_text(host_obj.get("hardware.systemInfo.model")),
        "cpu_model": cpu_model,
        "esxi_version": esxi,
        "bios_version": as_text(host_obj.get("hardware.biosInfo.biosVersion")),
        "component_name": "",
        "device_type": "",
        "vid": "",
        "did": "",
        "svid": "",
        "ssid": "",
        "firmware_version": "",
        "driver_name": "",
        "driver_version": "",
    }


def pci_lookup(host_obj: dict[str, Any]) -> dict[str, dict[str, Any]]:
    lookup: dict[str, dict[str, Any]] = {}
    for pci in as_list(host_obj.get("config.pciDevice")):
        if not isinstance(pci, dict):
            continue
        for key_name in ("id", "pci", "device"):
            key = normalize_pci_id(pci.get(key_name))
            if key:
                lookup[key] = pci
    return lookup


def pci_fields(pci: dict[str, Any] | None) -> dict[str, str]:
    pci = pci or {}
    return {
        "vid": hex4(pci.get("vendorId")),
        "did": hex4(pci.get("deviceId")),
        "svid": hex4(pci.get("subVendorId")),
        "ssid": hex4(pci.get("subDeviceId")),
    }


def component_name_from_pci(pci: dict[str, Any] | None, fallback: str = "") -> str:
    if not pci:
        return fallback
    return as_text(pci.get("deviceName")) or as_text(pci.get("name")) or fallback


def component_rows(host_obj: dict[str, Any], base: dict[str, str]) -> list[dict[str, str]]:
    rows: list[dict[str, str]] = []
    seen: set[tuple[str, str, str]] = set()
    by_pci = pci_lookup(host_obj)

    for pnic in as_list(host_obj.get("config.network.pnic")):
        if not isinstance(pnic, dict):
            continue
        pci_key = normalize_pci_id(pnic.get("pci"))
        pci = by_pci.get(pci_key)
        row = dict(base)
        row.update(pci_fields(pci))
        row["component_name"] = component_name_from_pci(pci, as_text(pnic.get("device")))
        row["device_type"] = "network"
        row["driver_name"] = as_text(pnic.get("driver"))
        row["driver_version"] = as_text(pnic.get("driverVersion"))
        row["firmware_version"] = as_text(pnic.get("firmwareVersion"))
        key = (row["component_name"], row["vid"] + row["did"] + row["svid"] + row["ssid"], row["driver_name"])
        if row["component_name"] and key not in seen:
            rows.append(row)
            seen.add(key)

    for hba in as_list(host_obj.get("config.storageDevice.hostBusAdapter")):
        if not isinstance(hba, dict):
            continue
        model = as_text(hba.get("model"))
        driver = as_text(hba.get("driver"))
        pci_key = normalize_pci_id(hba.get("pci")) or normalize_pci_id(hba.get("pciDevice"))
        pci = by_pci.get(pci_key)
        row = dict(base)
        row.update(pci_fields(pci))
        row["component_name"] = model or component_name_from_pci(pci, as_text(hba.get("device")))
        row["device_type"] = normalize_device_type(as_text(hba.get("key")) or as_text(hba.get("device")), model, driver)
        row["driver_name"] = driver
        row["driver_version"] = as_text(hba.get("driverVersion"))
        row["firmware_version"] = as_text(hba.get("firmwareVersion"))
        key = (row["component_name"], row["vid"] + row["did"] + row["svid"] + row["ssid"], row["driver_name"])
        if row["component_name"] and key not in seen:
            rows.append(row)
            seen.add(key)

    return rows


def collect_rows(
    host: str,
    username: str,
    password: str,
    port: int,
    verify_ssl: bool,
    timeout: int,
    soap_api_version: str,
) -> list[dict[str, str]]:
    client = VimSoapClient(
        host,
        username,
        password,
        port=port,
        verify_ssl=verify_ssl,
        timeout=timeout,
        soap_api_version=soap_api_version,
    )
    view: dict[str, str] | None = None
    try:
        client.retrieve_service_content()
        client.login()
        view = client.create_host_view()
        host_objects = client.retrieve_hosts(view)
        parent_refs = []
        for host_obj in host_objects:
            parent = host_obj.get("parent")
            if isinstance(parent, dict):
                parent_refs.append({"type": as_text(parent.get("_type")), "value": as_text(parent.get("_value"))})
        cluster_names = client.retrieve_names(parent_refs)

        rows: list[dict[str, str]] = []
        for host_obj in host_objects:
            base = host_base_record(host_obj, cluster_names)
            components = component_rows(host_obj, base)
            rows.extend(components or [base])
        return rows
    finally:
        if view:
            client.destroy_view(view)
        client.logout()


def write_csv(path: Path, rows: list[dict[str, str]]) -> None:
    with path.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=STANDARD_HEADERS)
        writer.writeheader()
        writer.writerows(rows)


def write_xlsx(path: Path, rows: list[dict[str, str]]) -> None:
    try:
        import openpyxl
        from openpyxl.styles import Font, PatternFill
    except ImportError as exc:
        raise RuntimeError("Writing .xlsx requires openpyxl. Use --output file.csv or install openpyxl.") from exc

    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Sheet1"
    ws.append(STANDARD_HEADERS)
    for row in rows:
        ws.append([row.get(header, "") for header in STANDARD_HEADERS])

    header_fill = PatternFill("solid", fgColor="459B36")
    for cell in ws[1]:
        cell.fill = header_fill
        cell.font = Font(bold=True, color="FFFFFF")
    ws.freeze_panes = "A2"
    ws.auto_filter.ref = ws.dimensions
    widths = {
        "A": 18,
        "B": 26,
        "C": 28,
        "D": 36,
        "E": 18,
        "F": 18,
        "G": 34,
        "H": 16,
        "I": 10,
        "J": 10,
        "K": 10,
        "L": 10,
        "M": 22,
        "N": 18,
        "O": 24,
    }
    for col, width in widths.items():
        ws.column_dimensions[col].width = width
    path.parent.mkdir(parents=True, exist_ok=True)
    wb.save(path)


def write_rows(path: Path, rows: list[dict[str, str]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.suffix.lower() == ".csv":
        write_csv(path, rows)
    else:
        write_xlsx(path, rows)


def main() -> int:
    parser = argparse.ArgumentParser(
        description=(
            "Collect vCenter host hardware inventory into the standard compatibility-check template. "
            "Uses vCenter SOAP APIs directly and does not depend on pyvmomi."
        )
    )
    parser.add_argument("--vc", required=True, help="vCenter IP address or FQDN.")
    parser.add_argument("--username", required=True, help="vCenter username.")
    parser.add_argument("--password", help="vCenter password. If omitted, prompt securely.")
    parser.add_argument("--port", type=int, default=443, help="vCenter HTTPS port. Default: 443.")
    parser.add_argument(
        "--soap-api-version",
        default="auto",
        help="SOAP API version for soapAction, e.g. 7.0, 8.0, 9.0. Default: auto from /sdk/vimServiceVersions.xml.",
    )
    parser.add_argument(
        "--verify-ssl",
        action="store_true",
        help="Verify vCenter TLS certificate. By default self-signed certificate errors are ignored.",
    )
    parser.add_argument("--timeout", type=int, default=60, help="HTTP timeout in seconds. Default: 60.")
    parser.add_argument(
        "--output",
        required=True,
        help="Output .xlsx or .csv path using the standard template columns.",
    )
    args = parser.parse_args()

    password = args.password
    if password is None:
        password = getpass.getpass("vCenter password: ")

    rows = collect_rows(
        args.vc,
        args.username,
        password,
        args.port,
        args.verify_ssl,
        args.timeout,
        args.soap_api_version,
    )
    output = Path(args.output)
    write_rows(output, rows)

    host_count = len({row.get("host_name") for row in rows if row.get("host_name")})
    component_count = len([row for row in rows if row.get("component_name")])
    missing_versions = len(
        [
            row
            for row in rows
            if row.get("component_name") and (not row.get("firmware_version") or not row.get("driver_version"))
        ]
    )
    print(f"Wrote {len(rows)} rows to {output}")
    print(f"Hosts: {host_count}; component rows: {component_count}; rows missing firmware or driver version: {missing_versions}")
    if missing_versions:
        print(
            "Note: vCenter inventory APIs may not expose firmware_version/driver_version for every adapter. "
            "Blank cells are left in the standard template for manual completion or later enrichment."
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
