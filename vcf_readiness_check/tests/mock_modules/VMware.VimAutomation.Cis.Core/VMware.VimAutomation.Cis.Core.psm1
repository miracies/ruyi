function Connect-CisServer { param($Server, $Credential, [switch]$NotDefault, $ErrorAction) [pscustomobject]@{ Name = $Server } }
function Disconnect-CisServer { param($Server, $Confirm, $ErrorAction) }
function Get-CisService {
    param($Server, $Name, $ErrorAction)
    $service = [pscustomobject]@{}
    if ($Name -like '*enablement.software') {
        $service | Add-Member ScriptMethod get { param($clusterId) if ($env:VCF_MOCK_CIS_DENIED -eq '1') { throw 'com.vmware.vapi.std.errors.unauthorized' }; [pscustomobject]@{ enabled = $true } }
    } elseif ($Name -like '*topology.nodes') {
        $service | Add-Member ScriptMethod list { param($filter) if ($env:VCF_MOCK_CIS_DENIED -eq '1') { throw 'com.vmware.vapi.std.errors.unauthorized' }; @([pscustomobject]@{ type = 'VCSA_EMBEDDED' }) }
    } else { throw 'Unexpected mock service' }
    return $service
}
Export-ModuleMember -Function *
