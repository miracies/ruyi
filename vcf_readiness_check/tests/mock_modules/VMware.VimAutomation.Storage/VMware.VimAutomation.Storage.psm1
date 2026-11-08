function Get-VsanClusterConfiguration {
    param($Cluster, $Server, $ErrorAction)
    if ($env:VCF_MOCK_VSAN_STRETCHED -eq '1') {
        return [pscustomobject]@{ VsanEnabled = $true; StretchedClusterEnabled = $true; WitnessHost = [pscustomobject]@{ Name = 'witness' } }
    }
    [pscustomobject]@{ VsanEnabled = $false; StretchedClusterEnabled = $false }
}
function Get-VsanFaultDomain {
    param($VMHost, $Server, $ErrorAction)
    [pscustomobject]@{ Name = $(if ($VMHost.Name -in @('esx1','esx2')) { 'site-a' } else { 'site-b' }) }
}
Export-ModuleMember -Function *
