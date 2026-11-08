# VCF 9.1 收敛准备检查

本工具以 PowerCLI 只读采集一个 vCenter 的完整可见清单，并可连接 NSX Manager，检查现有 vSphere 环境收敛为新 VCF 管理域的准备情况。结果分别展示简单部署和高可用部署。支持目标 9.1.0、9.1.1；未建立精确规则的补丁版本会保留待确认项。

**本工具不能代替 Broadcom 互操作性矩阵、容量规划或 VCF Installer 的官方预检查。** 检查结果仅反映采集到的数据和文档规则快照，不会部署、升级或修改 vSphere/NSX 配置。

## 环境要求

- Windows、PowerShell 7.4 或更高版本。
- [VCF PowerCLI 9.1.x](https://developer.broadcom.com/tools/vcf-powercli/latest/)，包括 `VMware.VimAutomation.Core`、`VMware.VimAutomation.Vds`、`VMware.VimAutomation.Storage` 和 CIS 模块。旧版 VMware.PowerCLI 13.3 会提示版本未验证；安装或迁移请参考[官方指南](https://developer.broadcom.com/powercli/installation-guide)。
- Python 3.10+ 和 `openpyxl`：`python -m pip install -r .\vcf_readiness_check\requirements.txt`。
- vCenter 账号须能读取整个 vCenter 的清单、主机配置、数据存储、网络、vSAN 和 vLCM 映像状态；可选 NSX 账号须能读取版本、集群和 Compute Manager。权限不足可能使结果为待确认，vCenter 也可能按权限隐藏清单对象。拓扑接口需要 [`System.Read`](https://developer.broadcom.com/xapis/vsphere-automation-api/latest/api/vcenter/topology/nodes/get/)，vLCM 映像模式查询需要集群上的 [`VcIntegrity.lifecycleSettings.Read`](https://developer.broadcom.com/xapis/vsphere-automation-api/latest/api/esx/settings/clusters/cluster/enablement/software/get/)；请管理员确认权限及其作用范围。
- 硬件在线查询需要连接 `https://compatibilityguide.broadcom.com`，会向该站点提交硬件型号、CPU 类型和 PCI ID 等查询条件。网络不可用时，硬件项标记为待确认。

## 使用方法

在仓库根目录执行，按提示分别输入只读凭据。`-VCenterVmName` 使用此 vCenter 清单中 vCenter 虚拟机的**准确名称**，用于识别管理域主集群和虚拟机网络；无法识别时相关结果为待确认。

```powershell
Copy-Item .\vcf_readiness_check\manual-input.example.json .\vcf-input.json
# 编辑 vcf-input.json，填写已确认的 Aria 版本和部署规划。
pwsh -File .\vcf_readiness_check\Invoke-VcfReadinessCheck.ps1 `
  -VCenter vc.example.com `
  -TargetVersion 9.1.1 `
  -NsxServer nsx.example.com `
  -VCenterVmName vcenter `
  -InputFile .\vcf-input.json `
  -OutputDirectory D:\vcf-reports
```

也可以在 PowerShell 7 会话中传入 `PSCredential`，避免将密码放在命令行：

```powershell
$vcCredential = Get-Credential -Message 'vCenter 只读账号'
$nsxCredential = Get-Credential -Message 'NSX 只读账号'
.\vcf_readiness_check\Invoke-VcfReadinessCheck.ps1 `
  -VCenter vc.example.com -TargetVersion 9.1.0 -NsxServer nsx.example.com `
  -VCenterVmName vcenter -InputFile .\vcf-input.json `
  -VCenterCredential $vcCredential -NsxCredential $nsxCredential
```

未提供 `-NsxServer` 时不会连接 NSX，未证实的注册状态保持待确认。`-SkipHardwareQuery` 可在离线时生成报告，但硬件兼容性会是待确认。默认验证 TLS 证书；如需临时连接自签名证书，可显式添加 `-SkipCertificateCheck`，报告会显示警告，PowerCLI 的会话证书设置随后恢复。

工具在输出目录中新建带时间和随机后缀的子目录，生成 `report.xlsx`、`report.json`、`inventory.json` 和 `hardware.json`。报告和清单含环境名称、配置与硬件信息，应按内部运维资料保存；凭据不会写入这些文件。

## 人工输入

输入文件为 UTF-8 JSON，模板中的 `null` 表示未知，不代表否。只允许下列字段；不要在输入文件中放密码、令牌或其他凭据。

| 字段 | 含义 |
| --- | --- |
| `nsx_registered` | 已确认的 vCenter NSX 注册状态：`true`、`false` 或 `null`。`false` 表示已核实没有任何 NSX 注册，不能仅凭未提供 `-NsxServer` 或单个 Manager 查询失败填写。 |
| `nsx_deployment_count` | 人工核实管理此 vCenter 的**独立 NSX Manager 实例/部署总数**：`0`、`1`、`2` 等非负整数，未知时为 `null`。一个 NSX Manager 集群的多个节点属于同一个实例，不按节点数填写。`0`、`1` 在多实例检查中通过，`2` 或更多为不通过。与注册状态或已采集关联冲突时标记待确认。 |
| `nsx_version` | 无法采集时可填已确认的 NSX 版本和构建号；与采集值冲突时不会覆盖采集结果。 |
| `elm_enabled`、`vcha_enabled`、`sddc_registered` | 人工确认的状态；与自动采集冲突时标记待确认。 |
| `aria_operations`、`aria_automation` | 使用 `{"present": true, "version": "8.18.6"}` 的形式。不存在时 `present` 为 `false`；未知时为 `null`。 |
| `aria_lifecycle` | Aria Suite Lifecycle / Identity 组件的简短版本说明，仍需人工核验依赖。 |
| `principal_storage` | 管理域主集群规划使用的主存储，填 `vsan`、`external` 或 `null`。 |
| `new_management_components` | 是否需要新部署文档所列的管理组件，填 `true`、`false` 或 `null`。 |
| `clusters` | 可按集群 ID 或名称填写拉伸 vSAN 的两个故障域主机数及 witness 是否位于独立区域。 |
| `vmkernel_tep` | 可按主机和 VMkernel 名称标记是否为 NSX Host TEP，以识别允许动态地址的例外。 |

例如，仅在现场已确认这些事实后填写：

```json
{
  "nsx_registered": true,
  "nsx_deployment_count": 1,
  "aria_operations": {"present": true, "version": "8.18.6"},
  "aria_automation": {"present": true, "version": "8.18.1"},
  "principal_storage": "vsan",
  "new_management_components": true,
  "clusters": {
    "domain-c1": {"fault_domain_host_counts": [2, 2], "witness_separate_zone": true}
  },
  "vmkernel_tep": {"esx01.example.com": {"vmk2": true}}
}
```

## 结果解释和边界

- 单项状态为“通过、不通过、警告、待确认、不适用”。**通过只表示该行“要求”所列条件满足**：例如 vCenter 最低版本通过不代表完整升级路径通过；共享数据存储读写通过不代表硬件兼容或容量通过。报告同时列明每项范围和后续检查。汇总按不通过、待确认、警告的顺序反映最严重状态；即使没有发现阻断项，也必须完成官方预检查。
- NSX 多实例检查不会把单个 Manager 的查询当成全部注册清单。未查询时报告写明未查询；已人工确认没有任何注册，或提供完整独立实例总数后，该项可得出通过/不通过。仅确认有注册而未确认总数时仍为待确认。若已有 NSX，只有已确认与该 vCenter 关联的 Manager，其自动采集版本才用于该 vCenter 的版本判断。
- 版本检查区分最低版本与精确升级路径。已编码的回退版本示例包括 vCenter/ESX 8.0 U3j、U3k 和 NSX 4.2.4 的指定构建；其他构建或补丁需在[互操作性矩阵](https://interopmatrix.broadcom.com/)确认。规则来源包括 [KB 450972](https://knowledge.broadcom.com/external/article/450972) 和 [KB 448135](https://knowledge.broadcom.com/external/article/448135)。
- 检查 DRS、vLCM、VDS、VMkernel、共享存储、vSAN 拓扑和双节点 ROBO 等。单主机集群及独立主机按文档例外提示人工管理。两节点 vSAN 同时涉及 ROBO 和主集群条件，即使基础条件满足也需 Installer 复核。
- 服务器 HCL 查询使用现有兼容性工具的查询客户端；型号候选本身不足以确认 CPU、BIOS 和目标补丁，结果保持待确认。I/O 只有在详情中的四项 PCI ID 唯一匹配、当前驱动与固件和 `ESXi 9.1` 认证组合精确一致、且记录不含需复核的说明或限制时才标记通过；目标映像驱动、目标补丁、vSAN 磁盘和 OEM 附加组件仍须单独核验。未找到记录、多个候选或接口错误不视为不兼容或通过。
- 全部 NSX 注册、SDDC Manager 关联、第三方虚拟交换机、自定义端口、部署网络视角下的 DNS/NTP/端口、许可和详细容量规划无法仅靠当前采集保证，报告会列为待确认或要求人工确认。人工输入和自动采集冲突时也会标记待确认。
- 本工具只用于“现有 vSphere 收敛到新的 VCF 管理域”；导入已有 VCF 工作负载域和现有 VCF 升级需要不同规则。

## 测试

```powershell
python -m unittest discover -s .\vcf_readiness_check\tests -p 'test_*.py' -v
pwsh -NoProfile -File .\vcf_readiness_check\tests\test_collector.ps1
```

第二条命令仅在临时目录使用模拟 PowerCLI 和 NSX 接口，不连接生产环境。实际使用前，仍需在具备只读权限的测试环境与官方 Installer 预检查对照。
