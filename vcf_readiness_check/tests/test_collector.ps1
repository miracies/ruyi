# Integration test: exercise the actual entry point against isolated mock modules.
$ErrorActionPreference = 'Stop'
$toolRoot = Split-Path -Parent $PSScriptRoot
$env:PSModulePath = (Join-Path $PSScriptRoot 'mock_modules') + [IO.Path]::PathSeparator + $env:PSModulePath
$tempBase = [IO.Path]::GetFullPath([IO.Path]::GetTempPath()).TrimEnd([IO.Path]::DirectorySeparatorChar) + [IO.Path]::DirectorySeparatorChar
$testDir = Join-Path $tempBase ('vcf-readiness-test-' + [guid]::NewGuid().ToString('N'))
New-Item -ItemType Directory -Path $testDir | Out-Null
$env:VCF_MOCK_ACTIONS = Join-Path $testDir 'actions.txt'
$fakeSecret = 'test-only-never-output-42'
$credential = [pscredential]::new('reader', (ConvertTo-SecureString $fakeSecret -AsPlainText -Force))

function Assert-True($Value, [string]$Message) { if (-not $Value) { throw "Assertion failed: $Message" } }

try {
    $facts = Join-Path $testDir 'manual.json'
    @{ aria_operations = @{ present = $true; version = '8.18.6' }; aria_automation = @{ present = $true; version = '8.18.1' };
        nsx_deployment_count = 1;
        principal_storage = 'external'; new_management_components = $true;
        clusters = @{ 'domain-c1' = @{ witness_separate_zone = $true } } } |
        ConvertTo-Json -Depth 10 | Set-Content -LiteralPath $facts -Encoding utf8
    $argsForTool = @{ VCenter = 'vc.example.test'; TargetVersion = '9.1.1'; NsxServer = 'nsx.example.test';
        VCenterVmName = 'vcenter'; InputFile = $facts; OutputDirectory = $testDir;
        VCenterCredential = $credential; NsxCredential = $credential; SkipHardwareQuery = $true }
    & (Join-Path $toolRoot 'Invoke-VcfReadinessCheck.ps1') @argsForTool
    $run = @(Get-ChildItem -LiteralPath $testDir -Directory -Filter 'vcf-readiness-*')[0]
    $inv = Get-Content -Raw -LiteralPath (Join-Path $run.FullName 'inventory.json') | ConvertFrom-Json -AsHashtable
    $report = Get-Content -Raw -LiteralPath (Join-Path $run.FullName 'report.json') | ConvertFrom-Json -AsHashtable
    Assert-True ($inv.hosts.Count -eq 4) 'all hosts were collected'
    Assert-True ($inv.clusters.Count -eq 1 -and $inv.clusters[0].host_ids.Count -eq 4) 'cluster membership was preserved'
    Assert-True ($inv.vcenter.primary_cluster_id -eq 'domain-c1') 'vCenter VM placement was collected'
    Assert-True ($inv.vcenter.vm_networks[0].switch_kind -eq 'vds') 'vCenter VM distributed network'
    Assert-True ($inv.vcenter.vcha_enabled -eq $false -and $inv.vcenter.elm_enabled -eq $false) 'VCHA and ELM reads'
    Assert-True ($inv.clusters[0].lifecycle_image -eq $true) 'vLCM enablement was collected'
    Assert-True ($inv.nsx.vc_registered -eq $true -and $inv.nsx.version -like '4.2.4*') 'NSX association and version'
    Assert-True (@($report.results | Where-Object { $_.id -eq 'NSX-MULTIPLE' -and $_.status -eq '通过' }).Count -eq 1) 'attested NSX deployment count is used'
    Assert-True ($inv.hosts[0].vmkernel.Count -eq 2 -and $inv.hosts[0].vmkernel[0].switch_kind -eq 'vds') 'VMkernel network'
    Assert-True ($inv.hosts[0].vmkernel[1].portgroup -eq 'dvportgroup-1') 'distributed VMkernel port group key'
    Assert-True ($inv.hosts[0].hardware.components[0].vid -eq '8086') 'PCI ID normalization'
    Assert-True ($inv.datastores[0].mounts.Count -eq 4) 'per-host datastore mounts'
    Assert-True (@($report.results | Where-Object { $_.id -eq 'SHARED-STORAGE' -and $_.status -eq '通过' }).Count -eq 1) 'shared storage result'
    Assert-True (Test-Path -LiteralPath (Join-Path $run.FullName 'report.xlsx')) 'Excel report exists'

    $unknownFacts = Get-Content -Raw -LiteralPath $facts | ConvertFrom-Json -AsHashtable
    $unknownFacts.Remove('nsx_deployment_count')
    $unknownFacts | ConvertTo-Json -Depth 10 | Set-Content -LiteralPath $facts -Encoding utf8
    $env:VCF_MOCK_NSX_FAILURE = '1'
    $env:VCF_MOCK_VSAN_STRETCHED = '1'
    $env:VCF_MOCK_CIS_DENIED = '1'
    $argsForTool.SkipCertificateCheck = $true
    & (Join-Path $toolRoot 'Invoke-VcfReadinessCheck.ps1') @argsForTool
    $runs = @(Get-ChildItem -LiteralPath $testDir -Directory -Filter 'vcf-readiness-*' | Sort-Object LastWriteTime)
    Assert-True ($runs.Count -eq 2) 'each run has an isolated directory'
    $failedRun = $runs[-1]
    $failed = Get-Content -Raw -LiteralPath (Join-Path $failedRun.FullName 'report.json') | ConvertFrom-Json -AsHashtable
    $stretched = Get-Content -Raw -LiteralPath (Join-Path $failedRun.FullName 'inventory.json') | ConvertFrom-Json -AsHashtable
    Assert-True (@($failed.results | Where-Object { $_.id -eq 'NSX-CONNECTION' -and $_.status -eq '待确认' }).Count -eq 1) 'unreachable NSX is unknown'
    Assert-True (@($failed.results | Where-Object { $_.id -eq 'NSX-MULTIPLE' -and $_.status -eq '待确认' }).Count -eq 1) 'unreachable NSX does not prove the deployment count'
    Assert-True (@($failed.results | Where-Object { $_.id -eq 'COLLECTION-ERROR' -and $_.observed -eq 'PermissionDenied' }).Count -eq 2) 'CIS authorization failures are classified'
    Assert-True ($stretched.clusters[0].vsan.fault_domain_host_counts.Count -eq 2) 'vSAN fault domains were collected'
    Assert-True (@($failed.results | Where-Object { $_.id -eq 'VSAN-STRETCHED' -and $_.status -eq '通过' }).Count -eq 1) 'vSAN 9.1.1 topology result'
    Assert-True (@($failed.results | Where-Object { $_.id -eq 'CERTIFICATE-VALIDATION' -and $_.status -eq '警告' }).Count -eq 1) 'certificate override is visible'
    $actions = @(Get-Content -LiteralPath $env:VCF_MOCK_ACTIONS)
    Assert-True ($actions[-2] -eq 'Ignore' -and $actions[-1] -eq 'Fail') 'certificate policy restored'
    $env:VCF_MOCK_VC_FAILURE = '1'
    & (Join-Path $toolRoot 'Invoke-VcfReadinessCheck.ps1') @argsForTool
    $runs = @(Get-ChildItem -LiteralPath $testDir -Directory -Filter 'vcf-readiness-*' | Sort-Object LastWriteTime)
    Assert-True ($runs.Count -eq 3) 'vCenter failure still produces a report'
    $unreachable = Get-Content -Raw -LiteralPath (Join-Path $runs[-1].FullName 'report.json') | ConvertFrom-Json -AsHashtable
    Assert-True (@($unreachable.results | Where-Object { $_.id -eq 'VC-CONNECTION' -and $_.status -eq '待确认' }).Count -eq 1) 'unreachable vCenter is unknown'
    foreach ($file in Get-ChildItem -LiteralPath $testDir -Filter '*.json' -Recurse) {
        Assert-True (-not (Select-String -SimpleMatch -Quiet -LiteralPath $file.FullName -Pattern $fakeSecret)) 'credentials are not written to JSON'
    }
    $env:VCF_MOCK_SECRET = $fakeSecret
    foreach ($file in Get-ChildItem -LiteralPath $testDir -Filter '*.xlsx' -Recurse) {
        & python -c 'import os,sys,zipfile; z=zipfile.ZipFile(sys.argv[1]); s=os.environ["VCF_MOCK_SECRET"].encode(); assert all(s not in z.read(n) for n in z.namelist())' $file.FullName
        Assert-True ($LASTEXITCODE -eq 0) 'credentials are not written to Excel'
    }
    Write-Output 'Mock PowerCLI and NSX integration: PASS'
} finally {
    $resolved = [IO.Path]::GetFullPath($testDir)
    if ($resolved.StartsWith($tempBase, [StringComparison]::OrdinalIgnoreCase) -and
        (Split-Path -Leaf $resolved).StartsWith('vcf-readiness-test-')) {
        Remove-Item -LiteralPath $resolved -Recurse -Force -ErrorAction SilentlyContinue
    }
}
