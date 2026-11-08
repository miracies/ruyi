#Requires -Version 7.4
<#
.SYNOPSIS
Read-only readiness assessment for converging vSphere to VCF 9.1.
.DESCRIPTION
Collects a vCenter-wide inventory with PowerCLI and, optionally, NSX Manager
read-only REST endpoints. Rules and XLSX output are implemented in Python.
The tool never starts a VCF deployment or changes vSphere configuration.
#>
[CmdletBinding()]
param(
    [Parameter(Mandatory)] [string] $VCenter,
    [Parameter(Mandatory)] [ValidatePattern('^9\.1\.(0|1)(\.\d+)?$')] [string] $TargetVersion,
    [string] $NsxServer,
    [string] $VCenterVmName,
    [string] $InputFile,
    [string] $OutputDirectory = (Join-Path (Get-Location) 'vcf_readiness_reports'),
    [pscredential] $VCenterCredential,
    [pscredential] $NsxCredential,
    [string] $Python = 'python',
    [switch] $SkipCertificateCheck,
    [switch] $SkipHardwareQuery
)

$ErrorActionPreference = 'Stop'
if ($TargetVersion -in @('9.1.0', '9.1.1')) { $TargetVersion += '.0' }
if ($InputFile -and -not (Test-Path -LiteralPath $InputFile -PathType Leaf)) {
    throw 'InputFile does not exist.'
}
if (-not (Get-Command $Python -ErrorAction SilentlyContinue)) { throw "Python executable not found: $Python" }
& $Python -c 'import sys, openpyxl; sys.exit(0 if sys.version_info >= (3,10) else 1)'
if ($LASTEXITCODE -ne 0) { throw 'Python 3.10+ and openpyxl are required.' }
if ($InputFile) {
    & $Python -c 'import json,sys; sys.path.insert(0,sys.argv[1]); from readiness import validate_manual; validate_manual(json.load(open(sys.argv[2],encoding="utf-8-sig")))' $PSScriptRoot (Resolve-Path -LiteralPath $InputFile).Path
    if ($LASTEXITCODE -ne 0) { throw 'Manual input is invalid; do not put credentials in the input file.' }
}

function Get-Field {
    param($Object, [string] $Path)
    $current = $Object
    foreach ($name in $Path.Split('.')) {
        if ($null -eq $current) { return $null }
        $property = $current.PSObject.Properties[$name]
        if ($null -eq $property) { return $null }
        try { $current = $property.Value } catch { return $null }
    }
    return $current
}

function Get-SafeErrorCategory {
    param($Record)
    # Classify known authorization faults without persisting server messages,
    # session tokens or credentials in the inventory or report.
    $message = [string]$Record.Exception.Message
    if ($message -match '(?i)com\.vmware\.vapi\.std\.errors\.unauthorized|permission\.denied|insufficient privileges') {
        return 'PermissionDenied'
    }
    return $Record.Exception.GetType().Name
}

function Get-MoRef {
    param($Object)
    $value = Get-Field $Object 'ExtensionData.MoRef.Value'
    if ($null -eq $value) { $value = Get-Field $Object 'MoRef.Value' }
    if ($null -eq $value) { $value = Get-Field $Object 'Value' }
    if ($null -eq $value) { return $null }
    return [string] $value
}

function Convert-Hex4 {
    param($Value)
    if ($null -eq $Value -or [string]::IsNullOrWhiteSpace([string]$Value)) { return $null }
    try { return ('{0:x4}' -f ([int]$Value -band 0xffff)) } catch { return $null }
}

function New-Component {
    param($Device, $Pci, [string] $Kind)
    return [ordered]@{
        name = (Get-Field $Device 'Model') ?? (Get-Field $Pci 'DeviceName') ?? (Get-Field $Device 'Device')
        kind = $Kind
        vid = Convert-Hex4 (Get-Field $Pci 'VendorId')
        did = Convert-Hex4 (Get-Field $Pci 'DeviceId')
        svid = Convert-Hex4 (Get-Field $Pci 'SubVendorId')
        ssid = Convert-Hex4 (Get-Field $Pci 'SubDeviceId')
        driver = Get-Field $Device 'Driver'
        driver_version = Get-Field $Device 'DriverVersion'
        firmware = Get-Field $Device 'FirmwareVersion'
    }
}

function Invoke-NsxGet {
    param([string] $Path)
    $parameters = @{
        Uri = "https://$NsxServer$Path"
        Authentication = 'Basic'
        Credential = $NsxCredential
        Method = 'Get'
        TimeoutSec = 20
        ErrorAction = 'Stop'
    }
    if ($SkipCertificateCheck) { $parameters.SkipCertificateCheck = $true }
    return Invoke-RestMethod @parameters
}

$requiredModules = @('VMware.VimAutomation.Core', 'VMware.VimAutomation.Vds', 'VMware.VimAutomation.Storage')
foreach ($module in $requiredModules) {
    if (-not (Get-Module -ListAvailable -Name $module)) { throw "Required PowerCLI module is missing: $module" }
    Import-Module $module -ErrorAction Stop
}
$powerCli = Get-Module -ListAvailable VCF.PowerCLI | Sort-Object Version -Descending | Select-Object -First 1
$powerCliUnverified = -not $powerCli -or $powerCli.Version -lt [version]'9.1'
if ($powerCliUnverified) {
    Write-Warning 'VCF.PowerCLI 9.1.x was not found. Older VMware.PowerCLI is unverified for this tool; missing data will be marked unknown.'
}
if (-not $VCenterCredential) { $VCenterCredential = Get-Credential -Message "vCenter read-only credential for $VCenter" }
if ($NsxServer -and -not $NsxCredential) { $NsxCredential = Get-Credential -Message "NSX Manager read-only credential for $NsxServer" }
if (-not $VCenterCredential -or ($NsxServer -and -not $NsxCredential)) { throw 'Credential entry was cancelled.' }

$runName = 'vcf-readiness-' + (Get-Date -Format 'yyyyMMdd-HHmmss') + '-' + [guid]::NewGuid().ToString('N').Substring(0, 6)
$runDirectory = Join-Path $OutputDirectory $runName
New-Item -ItemType Directory -Path $runDirectory -Force | Out-Null
$inventoryPath = Join-Path $runDirectory 'inventory.json'
$hardwarePath = Join-Path $runDirectory 'hardware.json'
$reportPath = Join-Path $runDirectory 'report.json'
$xlsxPath = Join-Path $runDirectory 'report.xlsx'

$errors = [System.Collections.Generic.List[object]]::new()
if ($powerCliUnverified) { $errors.Add(@{ source = 'VCF PowerCLI version'; type = 'NotVerified' }) }
$inventory = [ordered]@{
    vcenter = [ordered]@{ name = $VCenter; version = $null; build = $null; connection_ok = $false; primary_cluster_id = $null; vm_name = $null; vm_networks = $null;
        elm_enabled = $null; vcha_enabled = $null; sddc_registered = $null }
    hosts = @(); clusters = @(); switches = @(); switches_complete = $false; datastores = $null
    nsx = [ordered]@{ server = $NsxServer; queried = [bool]$NsxServer; version = $null; vc_registered = $null;
        cluster_status = $null; compute_managers = $null }
    collection_errors = $errors
    certificate_validation = -not [bool]$SkipCertificateCheck
}

$viServer = $null
$cisServer = $null
$oldCertificateAction = $null
try {
    $oldCertificateAction = (Get-PowerCLIConfiguration -Scope Session).InvalidCertificateAction
    $certificateAction = if ($SkipCertificateCheck) { 'Ignore' } else { 'Fail' }
    Set-PowerCLIConfiguration -Scope Session -InvalidCertificateAction $certificateAction -Confirm:$false | Out-Null
    $viServer = Connect-VIServer -Server $VCenter -Credential $VCenterCredential -NotDefault -ErrorAction Stop
    $inventory.vcenter.connection_ok = $true
    $inventory.vcenter.version = [string]$viServer.Version
    $inventory.vcenter.build = [string]$viServer.Build
    try {
        $serviceInstance = Get-View -Server $viServer -Id 'ServiceInstance' -ErrorAction Stop
        $inventory.vcenter.instance_uuid = Get-Field $serviceInstance 'Content.About.InstanceUuid'
        try {
            $ref = Get-Field $serviceInstance 'Content.FailoverClusterConfigurator'
            if ($ref) {
                $configurator = Get-View -Server $viServer -Id $ref -ErrorAction Stop
                $state = [string](Get-Field ($configurator.getVchaConfig()) 'State')
                if ($state -eq 'configured') { $inventory.vcenter.vcha_enabled = $true }
                elseif ($state -eq 'notConfigured') { $inventory.vcenter.vcha_enabled = $false }
            }
        } catch { $errors.Add(@{ source = 'vCenter VCHA'; type = $_.Exception.GetType().Name }) }
    } catch { $errors.Add(@{ source = 'vCenter service content'; type = $_.Exception.GetType().Name }) }

    # CIS supplies the vLCM feature-enable state. A failed login or permission
    # check leaves the corresponding per-cluster value unknown.
    try {
        Import-Module VMware.VimAutomation.Cis.Core -ErrorAction Stop
        $cisServer = VMware.VimAutomation.Cis.Core\Connect-CisServer -Server $VCenter -Credential $VCenterCredential -NotDefault -ErrorAction Stop
        $lcmService = VMware.VimAutomation.Cis.Core\Get-CisService -Server $cisServer -Name 'com.vmware.esx.settings.clusters.enablement.software' -ErrorAction Stop
    } catch {
        $lcmService = $null
        $errors.Add(@{ source = 'vLCM API'; type = $_.Exception.GetType().Name })
    }
    if ($cisServer) {
        try {
            $topologyService = VMware.VimAutomation.Cis.Core\Get-CisService -Server $cisServer -Name 'com.vmware.vcenter.topology.nodes' -ErrorAction Stop
            $nodes = @($topologyService.list($null))
            $centers = @($nodes | Where-Object { [string]$_.type -in @('VCSA_EMBEDDED', 'VCSA_EXTERNAL') })
            if ($centers.Count -eq 1) { $inventory.vcenter.elm_enabled = $false }
            elseif ($centers.Count -gt 1) { $inventory.vcenter.elm_enabled = $true }
        } catch { $errors.Add(@{ source = 'vCenter topology'; type = (Get-SafeErrorCategory $_) }) }
    }

    try { $clusterObjects = @(Get-Cluster -Server $viServer -ErrorAction Stop) }
    catch { $clusterObjects = @(); $errors.Add(@{ source = 'clusters'; type = $_.Exception.GetType().Name }) }
    try { $hostObjects = @(Get-VMHost -Server $viServer -ErrorAction Stop) }
    catch { $hostObjects = @(); $errors.Add(@{ source = 'hosts'; type = $_.Exception.GetType().Name }) }
    try {
        $switchObjects = @(Get-VDSwitch -Server $viServer -ErrorAction Stop)
        $inventory.switches_complete = $true
        $inventory.switches = @($switchObjects | ForEach-Object {
            [ordered]@{ name = $_.Name; id = Get-MoRef $_; uuid = Get-Field $_ 'ExtensionData.Uuid'; version = [string]$_.Version }
        })
    } catch { $errors.Add(@{ source = 'distributed switches'; type = $_.Exception.GetType().Name }) }

    foreach ($cluster in $clusterObjects) {
        $clusterView = $cluster.ExtensionData
        $clusterId = Get-MoRef $cluster
        $hostRefs = $null
        $hostProperty = Get-Field $clusterView 'Host'
        if ($null -ne $hostProperty) { $hostRefs = @($hostProperty | ForEach-Object { Get-MoRef $_ }) }
        $imageEnabled = $null
        if ($lcmService) {
            try { $imageEnabled = Get-Field ($lcmService.get($clusterId)) 'enabled' }
            catch { $errors.Add(@{ source = "vLCM $clusterId"; type = (Get-SafeErrorCategory $_) }) }
        }
        $vsan = [ordered]@{ enabled = $null; stretched = $null; witness_present = $null;
            witness_separate_zone = $null; fault_domain_host_counts = $null;
            admission_cpu_percent = Get-Field $clusterView 'ConfigurationEx.DasConfig.AdmissionControlPolicy.CpuFailoverResourcesPercent';
            admission_memory_percent = Get-Field $clusterView 'ConfigurationEx.DasConfig.AdmissionControlPolicy.MemoryFailoverResourcesPercent' }
        try {
            $vsanConfig = Get-VsanClusterConfiguration -Cluster $cluster -Server $viServer -ErrorAction Stop
            $vsan.enabled = Get-Field $vsanConfig 'VsanEnabled'
            $vsan.stretched = Get-Field $vsanConfig 'StretchedClusterEnabled'
            if ($vsan.stretched -eq $true) {
                $witness = Get-Field $vsanConfig 'WitnessHost'
                if ($witness) { $vsan.witness_present = $true }
            }
        } catch { $errors.Add(@{ source = "vSAN $clusterId"; type = $_.Exception.GetType().Name }) }
        $inventory.clusters += [ordered]@{
            id = $clusterId; name = [string]$cluster.Name; host_ids = $hostRefs
            drs_enabled = Get-Field $clusterView 'ConfigurationEx.DrsConfig.Enabled'
            drs_automation = [string](Get-Field $clusterView 'ConfigurationEx.DrsConfig.DefaultVmBehavior')
            lifecycle_image = $imageEnabled; vsan = $vsan
        }
    }

    foreach ($vmHost in $hostObjects) {
        $view = $vmHost.ExtensionData
        $hostId = Get-MoRef $vmHost
        $pci = @{}
        foreach ($device in @(Get-Field $view 'Hardware.PciDevice')) {
            if ($null -eq $device) { continue }
            $id = [string](Get-Field $device 'Id')
            if ($id) { $pci[$id.ToLowerInvariant()] = $device }
        }
        $components = @()
        foreach ($device in @(Get-Field $view 'Config.Network.Pnic')) {
            if ($null -eq $device) { continue }
            $key = [string](Get-Field $device 'Pci')
            $pciDevice = if ($key -and $pci.ContainsKey($key.ToLowerInvariant())) { $pci[$key.ToLowerInvariant()] } else { $null }
            $components += New-Component $device $pciDevice 'network'
        }
        foreach ($device in @(Get-Field $view 'Config.StorageDevice.HostBusAdapter')) {
            if ($null -eq $device) { continue }
            $key = [string](Get-Field $device 'Pci')
            $pciDevice = if ($key -and $pci.ContainsKey($key.ToLowerInvariant())) { $pci[$key.ToLowerInvariant()] } else { $null }
            $components += New-Component $device $pciDevice 'storage'
        }
        $vmkernel = $null
        try {
            $standardNames = @((Get-VirtualPortGroup -VMHost $vmHost -Standard -Server $viServer -ErrorAction Stop) | ForEach-Object { [string]$_.Name })
            $vmkernel = @(Get-VMHostNetworkAdapter -VMHost $vmHost -VMKernel -Server $viServer -ErrorAction Stop | ForEach-Object {
                $switchUuid = Get-Field $_ 'ExtensionData.Spec.DistributedVirtualPort.SwitchUuid'
                $portgroup = Get-Field $_ 'PortGroupName'
                if ([string]::IsNullOrWhiteSpace([string]$portgroup)) { $portgroup = Get-Field $_ 'ExtensionData.Portgroup' }
                if ([string]::IsNullOrWhiteSpace([string]$portgroup)) { $portgroup = Get-Field $_ 'ExtensionData.Spec.DistributedVirtualPort.PortgroupKey' }
                $kind = if ($switchUuid) { 'vds' } elseif ($portgroup -and $portgroup -in $standardNames) { 'standard' } else { $null }
                [ordered]@{ name = $_.Name; switch_kind = $kind; switch_id = $switchUuid; portgroup = $portgroup;
                    dhcp = Get-Field $_ 'ExtensionData.Spec.Ip.Dhcp'; is_nsx_tep = $null;
                    management = Get-Field $_ 'ManagementTrafficEnabled'; vmotion = Get-Field $_ 'VMotionEnabled' }
            })
        } catch { $errors.Add(@{ source = "VMkernel $hostId"; type = $_.Exception.GetType().Name }) }
        $cpus = @(Get-Field $view 'Hardware.CpuPkg')
        $cpu = if ($cpus.Count -and $cpus[0]) { Get-Field $cpus[0] 'Description' } else { $null }
        $inventory.hosts += [ordered]@{
            id = $hostId; name = [string]$vmHost.Name; cluster_id = Get-Field $view 'Parent.Value'; parent_type = Get-Field $view 'Parent.Type';
            version = [string]$vmHost.Version; build = [string]$vmHost.Build; connection_state = [string]$vmHost.ConnectionState;
            vmkernel = $vmkernel
            hardware = [ordered]@{ vendor = Get-Field $view 'Hardware.SystemInfo.Vendor'; model = Get-Field $view 'Hardware.SystemInfo.Model';
                cpu = $cpu; bios = Get-Field $view 'Hardware.BiosInfo.BiosVersion'; components = $components }
        }
    }

    foreach ($cluster in $inventory.clusters) {
        if ($cluster.vsan.stretched -ne $true -or -not $cluster.host_ids) { continue }
        try {
            $domainCounts = @{}
            foreach ($hostId in $cluster.host_ids) {
                $matches = @($hostObjects | Where-Object { (Get-MoRef $_) -eq $hostId })
                if ($matches.Count -ne 1) { throw 'Host not uniquely identified' }
                $domains = @(Get-VsanFaultDomain -VMHost $matches[0] -Server $viServer -ErrorAction Stop)
                if ($domains.Count -ne 1 -or -not $domains[0].Name) { throw 'Fault domain not uniquely identified' }
                $domainName = [string]$domains[0].Name
                if (-not $domainCounts.ContainsKey($domainName)) { $domainCounts[$domainName] = 0 }
                $domainCounts[$domainName]++
            }
            $cluster.vsan.fault_domain_host_counts = @($domainCounts.Values)
        } catch { $errors.Add(@{ source = "vSAN fault domains $($cluster.id)"; type = $_.Exception.GetType().Name }) }
    }

    try {
        $inventory.datastores = @(Get-Datastore -Server $viServer -ErrorAction Stop | ForEach-Object {
            $ds = $_
            $mounts = $null
            $mountObjects = Get-Field $ds 'ExtensionData.Host'
            if ($null -ne $mountObjects) {
                $mounts = @($mountObjects | ForEach-Object {
                    [ordered]@{ host_id = Get-Field $_ 'Key.Value'; accessible = Get-Field $_ 'MountInfo.Accessible';
                        mounted = Get-Field $_ 'MountInfo.Mounted'; access_mode = Get-Field $_ 'MountInfo.AccessMode' }
                })
            }
            [ordered]@{ name = [string]$ds.Name; type = [string]$ds.Type; free_gb = $ds.FreeSpaceGB; mounts = $mounts }
        })
    } catch { $errors.Add(@{ source = 'datastores'; type = $_.Exception.GetType().Name }) }

    if ($VCenterVmName) {
        try {
            $vmMatches = @(Get-VM -Server $viServer -Name $VCenterVmName -ErrorAction Stop | Where-Object { $_.Name -ceq $VCenterVmName })
            if ($vmMatches.Count -eq 1) {
                $vm = $vmMatches[0]
                $vmCluster = @(Get-Cluster -VM $vm -Server $viServer -ErrorAction Stop)
                $inventory.vcenter.vm_name = [string]$vm.Name
                if ($vmCluster.Count -eq 1) { $inventory.vcenter.primary_cluster_id = Get-MoRef $vmCluster[0] }
                try {
                    $inventory.vcenter.vm_networks = @(Get-NetworkAdapter -VM $vm -Server $viServer -ErrorAction Stop | ForEach-Object {
                        $switchUuid = Get-Field $_ 'ExtensionData.Backing.Port.SwitchUuid'
                        $standardName = Get-Field $_ 'ExtensionData.Backing.DeviceName'
                        $kind = if ($switchUuid) { 'vds' } elseif ($standardName) { 'standard' } else { $null }
                        [ordered]@{ name = [string]$_.Name; network = [string]$_.NetworkName; switch_kind = $kind }
                    })
                } catch { $errors.Add(@{ source = 'vCenter VM network'; type = $_.Exception.GetType().Name }) }
            } else { $errors.Add(@{ source = 'vCenter VM'; type = 'NotUnique' }) }
        } catch { $errors.Add(@{ source = 'vCenter VM'; type = $_.Exception.GetType().Name }) }
    }

    if ($NsxServer) {
        try {
            $node = Invoke-NsxGet '/api/v1/node/version'
            $inventory.nsx.version = Get-Field $node 'product_version'
        } catch { $errors.Add(@{ source = 'NSX version'; type = $_.Exception.GetType().Name }) }
        try {
            $state = Invoke-NsxGet '/api/v1/cluster/status'
            $inventory.nsx.cluster_status = Get-Field $state 'mgmt_cluster_status'
        } catch { $errors.Add(@{ source = 'NSX cluster'; type = $_.Exception.GetType().Name }) }
        try {
            $managers = @(); $cursor = $null; $pages = 0
            do {
                $suffix = if ($cursor) { '?cursor=' + [uri]::EscapeDataString($cursor) } else { '' }
                $page = Invoke-NsxGet "/api/v1/fabric/compute-managers$suffix"
                if ($null -eq $page.results) { throw 'Missing results' }
                $managers += @($page.results | ForEach-Object { [ordered]@{ server = $_.server; display_name = $_.display_name; id = $_.id } })
                $cursor = $page.cursor; $pages++
            } while ($cursor -and $pages -lt 100)
            if ($cursor) { throw 'Incomplete pagination' }
            $inventory.nsx.compute_managers = $managers
            if (@($managers | Where-Object { $_.server -and ([string]$_.server).TrimEnd('.') -ieq $VCenter.TrimEnd('.') }).Count -gt 0) {
                $inventory.nsx.vc_registered = $true
            }
        } catch { $errors.Add(@{ source = 'NSX compute managers'; type = $_.Exception.GetType().Name }) }
    }
} catch {
    $errors.Add(@{ source = 'vCenter connection or collection'; type = $_.Exception.GetType().Name })
    Write-Warning 'vCenter connection or collection did not complete; affected results will be marked unknown.'
} finally {
    if ($cisServer) { VMware.VimAutomation.Cis.Core\Disconnect-CisServer -Server $cisServer -Confirm:$false -ErrorAction SilentlyContinue | Out-Null }
    if ($viServer) { Disconnect-VIServer -Server $viServer -Confirm:$false -ErrorAction SilentlyContinue | Out-Null }
    if ($null -ne $oldCertificateAction) {
        Set-PowerCLIConfiguration -Scope Session -InvalidCertificateAction $oldCertificateAction -Confirm:$false -ErrorAction SilentlyContinue | Out-Null
    }
}

$inventory | ConvertTo-Json -Depth 40 | Set-Content -LiteralPath $inventoryPath -Encoding utf8
$hardwareArgs = @((Join-Path $PSScriptRoot 'hardware.py'), '--inventory', $inventoryPath, '--target', $TargetVersion, '--output', $hardwarePath)
if ($SkipHardwareQuery) { $hardwareArgs += '--offline' }
& $Python @hardwareArgs
if ($LASTEXITCODE -ne 0) { throw 'Hardware evaluation failed; no overall report was produced.' }
$ruleArgs = @((Join-Path $PSScriptRoot 'readiness.py'), '--inventory', $inventoryPath, '--target', $TargetVersion, '--hardware', $hardwarePath, '--output', $reportPath)
if ($InputFile) { $ruleArgs += @('--manual', (Resolve-Path -LiteralPath $InputFile).Path) }
& $Python @ruleArgs
if ($LASTEXITCODE -ne 0) { throw 'Readiness evaluation failed.' }
& $Python (Join-Path $PSScriptRoot 'write_report.py') --input $reportPath --output $xlsxPath
if ($LASTEXITCODE -ne 0) { throw 'Excel report generation failed; JSON is available.' }
Write-Host "Readiness report: $xlsxPath"
Write-Host "JSON report: $reportPath"
Write-Host "Inventory: $inventoryPath"
