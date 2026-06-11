# VMware 兼容性检查工具

本目录提供 VMware 主机兼容性检查工具，以及一个从 vCenter 采集必要信息的辅助工具。

主要用途：

- 从 ESXi 主机清单中检查服务器、BIOS、I/O 设备、固件和驱动版本是否符合 Broadcom Compatibility Guide。
- 生成 Excel 兼容性检查报告，报告中保留 Broadcom 查询链接，便于人工复核。
- 在没有现成输入表时，可先从 vCenter 自动采集主机硬件基础信息，生成标准输入模板。

## 工具说明

| 工具 | 作用 |
| --- | --- |
| `scripts/compat_check_tool.py` | 主工具。读取标准模板或 vivo 巡检表，查询 Broadcom Compatibility Guide，生成兼容性检查报告。 |
| `scripts/vcenter_collect_standard_template.py` | 辅助工具。从 vCenter 采集 ESXi 主机、集群、服务器型号、BIOS、CPU、PCI 设备、网卡、HBA、驱动和固件等信息，输出标准模板。 |
| `scripts/write_host_prod.mjs` | 报告写入工具，由主工具自动调用。 |
| `scripts/apply_host_prod_links.py` | 给报告结果列添加超链接和样式，由主工具自动调用。 |

`vcenter_collect_standard_template.py` 不依赖 `pyvmomi`，直接调用 vCenter SOAP / PropertyCollector 接口。默认不校验自签名证书，适用于常见 vSphere 7、8、9 环境。

## 依赖要求

- Python 3.10+
- Node.js，用于生成最终 Excel 报告
- `openpyxl`，用于读写 `.xlsx`
- vCenter 账号需要具备读取主机、集群和硬件配置的权限
- 运行兼容性检查时，本机需要能访问 Broadcom Compatibility Guide

## 推荐工作流

进入工具目录：

```powershell
cd D:\ruyi\compatibility_check
```

### 1. 从 vCenter 采集标准输入表

不建议把密码写在命令行中。省略 `--password` 时，脚本会提示交互输入密码：

```powershell
python .\scripts\vcenter_collect_standard_template.py `
  --vc 172.16.1.10 `
  --username administrator@vsphere.local `
  --output D:\compat_input_from_vc.xlsx
```

输出 CSV 也可以，按文件后缀自动判断：

```powershell
python .\scripts\vcenter_collect_standard_template.py `
  --vc 172.16.1.10 `
  --username administrator@vsphere.local `
  --output D:\compat_input_from_vc.csv
```

采集完成后，建议先打开模板检查 `firmware_version` 和 `driver_version` 是否有空值。vCenter 不一定能暴露所有适配器的固件和驱动版本，缺失时可人工补齐后再检查。

### 2. 生成兼容性检查报告

使用 vCenter 采集出的标准模板时，必须指定 `--input-format standard`：

```powershell
python .\scripts\compat_check_tool.py `
  --input D:\compat_input_from_vc.xlsx `
  --input-format standard `
  --output D:\host_prod.xlsx
```

如果输入是 vivo 巡检源表，可以使用默认格式：

```powershell
python .\scripts\compat_check_tool.py `
  --input D:\vivo_io_inspection.xlsx `
  --output D:\host_prod.xlsx
```

命令完成后会输出 `validation` 信息，用于确认主机数、集群数、报告块数量和部件行数量等基础校验结果。

## 常用参数

### vCenter 采集工具

| 参数 | 必填 | 默认值 | 说明 |
| --- | --- | --- | --- |
| `--vc` | 是 | 无 | vCenter IP 或 FQDN |
| `--username` | 是 | 无 | vCenter 用户名 |
| `--password` | 否 | 交互输入 | vCenter 密码 |
| `--output` | 是 | 无 | 输出文件路径，支持 `.xlsx` 或 `.csv` |
| `--port` | 否 | `443` | vCenter HTTPS 端口 |
| `--verify-ssl` | 否 | 不校验证书 | 启用 vCenter TLS 证书校验 |
| `--timeout` | 否 | `60` | HTTP 请求超时时间，单位秒 |
| `--soap-api-version` | 否 | `auto` | SOAP API 版本，通常保持默认即可 |

### 兼容性检查工具

| 参数 | 必填 | 默认值 | 说明 |
| --- | --- | --- | --- |
| `--input` | 是 | 无 | 输入 `.xlsx` 或 `.csv` 文件 |
| `--input-format` | 否 | `vivo-io-inspection` | 输入格式，可选 `vivo-io-inspection` 或 `standard` |
| `--output` | 是 | 无 | 输出报告 `.xlsx` 路径 |
| `--cache` | 否 | `D:\broadcom_hcl_cache.json` | Broadcom HCL 查询缓存文件 |
| `--payload-output` | 否 | 输出文件同名 `.json` | 输出中间 JSON，便于排查检查结论 |
| `--node` | 否 | 自动查找 | 指定 Node.js 可执行文件路径 |
| `--write-template` | 否 | 无 | 只生成标准输入模板并退出 |

生成空白标准模板：

```powershell
python .\scripts\compat_check_tool.py `
  --write-template D:\compat_input_template.xlsx
```

指定缓存文件：

```powershell
python .\scripts\compat_check_tool.py `
  --input D:\compat_input_from_vc.xlsx `
  --input-format standard `
  --output D:\host_prod.xlsx `
  --cache D:\broadcom_hcl_cache.json
```

输出排查用 JSON：

```powershell
python .\scripts\compat_check_tool.py `
  --input D:\compat_input_from_vc.xlsx `
  --input-format standard `
  --output D:\host_prod.xlsx `
  --payload-output D:\host_prod_debug_payload.json
```

## 标准输入字段

标准模板包含以下字段。使用 vCenter 采集工具时会自动生成这些列。

| 字段 | 说明 |
| --- | --- |
| `host_name` | ESXi 主机名称 |
| `cluster` | 主机所在集群 |
| `server_model` | 服务器型号 |
| `cpu_model` | CPU 型号 |
| `esxi_version` | ESXi 版本，建议包含 build，例如 `7.0.3-24585291` |
| `bios_version` | 当前 BIOS 版本 |
| `component_name` | 部件型号，例如网卡、RAID、SAS HBA、FC HBA |
| `device_type` | 部件类型，例如 `network`、`raid`、`sas`、`fc` |
| `vid` | PCI Vendor ID |
| `did` | PCI Device ID |
| `svid` | PCI Sub-Vendor ID |
| `ssid` | PCI Sub-System ID |
| `firmware_version` | 当前固件版本 |
| `driver_name` | 当前驱动名称 |
| `driver_version` | 当前驱动版本 |

## 报告内容

输出报告为 Excel 文件，主要包含以下列：

| 列名 | 说明 |
| --- | --- |
| `集群名称` | 主机所在集群 |
| `服务器型号` | 服务器型号、主机数量或主机 IP 范围 |
| `ESXi版本` | ESXi 版本 |
| `部件型号/硬件ID号` | 服务器型号、CPU、部件型号或硬件 ID |
| `当前固件驱动版本` | BIOS、固件版本或驱动版本 |
| `检查结果` | 兼容性结论或升级建议 |

常见检查结果包括：

- `检查结果：通过`
- `检查结果：待更新`
- `检查结果：非最佳版本`
- `检查结果：部分主机非最佳版本`
- `检查结果：不符合兼容性规范`
- `建议：保持当前BIOS版本`
- `建议：保持当前固件驱动版本`
- `建议：固件版本更新到...`
- `建议：驱动版本更新到...`

`检查结果：不符合兼容性规范` 会标红。结果单元格通常带有 Broadcom Compatibility Guide 超链接，但单元格文本只显示结论或建议，不直接显示 URL。

## 常见问题

### vCenter 证书报错

默认会忽略自签名证书错误。如果使用了 `--verify-ssl` 后证书校验失败，请确认 vCenter 证书链已被本机信任，或去掉 `--verify-ssl`。

### vCenter 连接失败

请检查：

- vCenter IP / FQDN 是否正确
- HTTPS 端口是否正确，默认是 `443`
- 本机是否能访问 `https://<vc>/sdk`
- 用户名和密码是否正确
- vCenter 账号是否有读取主机配置的权限

### 固件版本或驱动版本为空

这是常见情况，通常是 vCenter 标准接口没有暴露对应字段。采集工具不会编造版本号，会在模板中保留空值。

处理方式：

- 先人工补齐 `firmware_version` 和 `driver_version`
- 或通过其它深度采集方式补齐后，再运行 `compat_check_tool.py`
- 如果无法补齐，需要在报告中人工复核相关部件结论

### Broadcom 查询很慢

首次运行会访问 Broadcom Compatibility Guide 获取 HCL 数据，速度取决于网络和查询数量。建议保留 `broadcom_hcl_cache.json`，后续相同硬件 ID、ESXi 版本和驱动组合会优先复用缓存。

### 检查结果没有显示 URL

这是预期行为。报告单元格只显示结论，例如 `检查结果：待更新`，但单元格本身保留可点击超链接。

### 提示找不到 Node.js

`compat_check_tool.py` 生成 Excel 报告时会调用 Node.js。如果自动查找失败，可以使用 `--node` 指定路径：

```powershell
python .\scripts\compat_check_tool.py `
  --input D:\compat_input_from_vc.xlsx `
  --input-format standard `
  --output D:\host_prod.xlsx `
  --node C:\node\node.exe
```

也可以设置环境变量：

```powershell
$env:COMPAT_CHECK_NODE='C:\node\node.exe'
```

### vSphere 9 是否需要特殊参数

通常不需要。采集工具默认会自动读取 vCenter 暴露的 SOAP API 版本。如果自动识别失败，可以手工指定：

```powershell
python .\scripts\vcenter_collect_standard_template.py `
  --vc 172.16.1.10 `
  --username administrator@vsphere.local `
  --soap-api-version 9.0 `
  --output D:\compat_input_from_vc.xlsx
```

### 报告结论需要人工复核吗

建议复核以下情况：

- vCenter 采集结果中固件或驱动版本为空
- 服务器型号、CPU 型号或 PCI ID 信息不完整
- 报告中出现 `不符合兼容性规范`
- Broadcom 查询结果存在多个相近型号或多个厂商条目

兼容性检查报告用于快速定位风险和形成升级建议，最终变更前仍建议结合厂商文档、现场硬件配置和变更窗口进行确认。
