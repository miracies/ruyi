function Get-VDSwitch {
    param($Server, $ErrorAction)
    [pscustomobject]@{ Name = 'dvSwitch'; Version = '8.0.0'; ExtensionData = [pscustomobject]@{
            MoRef = [pscustomobject]@{ Value = 'dvs-1' }; Uuid = 'dvs-1' } }
}
Export-ModuleMember -Function *
