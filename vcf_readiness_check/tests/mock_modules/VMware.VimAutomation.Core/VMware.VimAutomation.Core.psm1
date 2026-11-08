$script:hostObjects = @()
for ($i = 1; $i -le 4; $i++) {
    $ref = [pscustomobject]@{ Value = "host-$i"; Type = 'HostSystem' }
    $view = [pscustomobject]@{
        MoRef = $ref
        Parent = [pscustomobject]@{ Value = 'domain-c1'; Type = 'ClusterComputeResource' }
        Hardware = [pscustomobject]@{ SystemInfo = [pscustomobject]@{ Vendor = 'ACME'; Model = 'Server X' };
            CpuPkg = @([pscustomobject]@{ Description = 'CPU-X' }); BiosInfo = [pscustomobject]@{ BiosVersion = '1.0' };
            PciDevice = @([pscustomobject]@{ Id = '0000:01:00.0'; VendorId = 32902; DeviceId = 4660;
                SubVendorId = 4660; SubDeviceId = 22136; DeviceName = 'NIC-X' }) }
        Config = [pscustomobject]@{ Network = [pscustomobject]@{ Pnic = @([pscustomobject]@{ Pci = '0000:01:00.0'; Device = 'vmnic0'; Driver = 'ixgben';
                DriverVersion = '1.0'; FirmwareVersion = '1.2' }) }; StorageDevice = [pscustomobject]@{ HostBusAdapter = @() } }
    }
    $script:hostObjects += [pscustomobject]@{ Name = "esx$i"; Version = '8.0.3'; Build = '25429389'; ConnectionState = 'Connected'; ExtensionData = $view }
}
$script:cluster = [pscustomobject]@{ Name = 'Primary'; ExtensionData = [pscustomobject]@{
    MoRef = [pscustomobject]@{ Value = 'domain-c1' }
    Host = @($script:hostObjects | ForEach-Object { $_.ExtensionData.MoRef })
    ConfigurationEx = [pscustomobject]@{ DrsConfig = [pscustomobject]@{ Enabled = $true; DefaultVmBehavior = 'fullyAutomated' };
        DasConfig = [pscustomobject]@{ AdmissionControlPolicy = [pscustomobject]@{ CpuFailoverResourcesPercent = 50; MemoryFailoverResourcesPercent = 50 } } }
} }

function Get-PowerCLIConfiguration { param($Scope) [pscustomobject]@{ InvalidCertificateAction = 'Fail' } }
function Set-PowerCLIConfiguration {
    param($Scope, $InvalidCertificateAction, $Confirm, $ErrorAction)
    if ($env:VCF_MOCK_ACTIONS) { Add-Content -LiteralPath $env:VCF_MOCK_ACTIONS -Value $InvalidCertificateAction }
}
function Connect-VIServer {
    param($Server, $Credential, [switch]$NotDefault, $ErrorAction)
    if ($env:VCF_MOCK_VC_FAILURE -eq '1') { throw 'Mock vCenter connection failure' }
    [pscustomobject]@{ Name = $Server; Version = '8.0.3'; Build = '25413364' }
}
function Disconnect-VIServer { param($Server, $Confirm, $ErrorAction) }
function Get-View {
    param($Server, $Id, $ErrorAction)
    if ([string]$Id -eq 'ServiceInstance') {
        return [pscustomobject]@{ Content = [pscustomobject]@{ About = [pscustomobject]@{ InstanceUuid = 'vc-uuid' };
                FailoverClusterConfigurator = [pscustomobject]@{ Value = 'vcha' } } }
    }
    $out = [pscustomobject]@{}
    $out | Add-Member ScriptMethod getVchaConfig { [pscustomobject]@{ State = 'notConfigured' } }
    return $out
}
function Get-Cluster { param($Server, $VM, $ErrorAction) return $script:cluster }
function Get-VMHost { param($Server, $ErrorAction) return $script:hostObjects }
function Get-VirtualPortGroup { param($VMHost, [switch]$Standard, $Server, $ErrorAction) [pscustomobject]@{ Name = 'Legacy' } }
function Get-VMHostNetworkAdapter {
    param($VMHost, [switch]$VMKernel, $Server, $ErrorAction)
    foreach ($index in 0..1) {
        [pscustomobject]@{ Name = "vmk$index"; PortGroupName = $(if ($index -eq 0) {'management'} else {''});
            ManagementTrafficEnabled = ($index -eq 0); VMotionEnabled = ($index -eq 1);
            ExtensionData = [pscustomobject]@{ Spec = [pscustomobject]@{
                DistributedVirtualPort = [pscustomobject]@{ SwitchUuid = 'dvs-1'; PortgroupKey = 'dvportgroup-1' }; Ip = [pscustomobject]@{ Dhcp = $false } } } }
    }
}
function Get-Datastore {
    param($Server, $ErrorAction)
    [pscustomobject]@{ Name = 'shared'; Type = 'VMFS'; FreeSpaceGB = 1000; ExtensionData = [pscustomobject]@{
        Host = @($script:hostObjects | ForEach-Object { [pscustomobject]@{ Key = $_.ExtensionData.MoRef;
                MountInfo = [pscustomobject]@{ Accessible = $true; Mounted = $true; AccessMode = 'readWrite' } } }) } }
}
function Get-VM { param($Server, $Name, $ErrorAction) [pscustomobject]@{ Name = 'vcenter' } }
function Get-NetworkAdapter {
    param($VM, $Server, $ErrorAction)
    [pscustomobject]@{ Name = 'Network adapter 1'; NetworkName = 'management'; ExtensionData = [pscustomobject]@{
            Backing = [pscustomobject]@{ Port = [pscustomobject]@{ SwitchUuid = 'dvs-1' } } } }
}
function Invoke-RestMethod {
    param($Uri, $Authentication, $Credential, $Method, $TimeoutSec, $ErrorAction, $SkipCertificateCheck)
    if ($env:VCF_MOCK_NSX_FAILURE -eq '1') { throw 'Mock access denied' }
    if ($Uri -match '/node/version$') { return [pscustomobject]@{ product_version = '4.2.4.0.0.25410638' } }
    if ($Uri -match '/cluster/status$') { return [pscustomobject]@{ mgmt_cluster_status = 'STABLE' } }
    if ($Uri -match '/fabric/compute-managers') { return [pscustomobject]@{ results = @([pscustomobject]@{
                server = 'vc.example.test'; display_name = 'vCenter'; id = 'cm-1' }); cursor = $null } }
    throw 'Unexpected mock URI'
}
Export-ModuleMember -Function *
