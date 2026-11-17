#Requires -Version 5.1
[CmdletBinding()]
param()
. (Join-Path $PSScriptRoot 'Common_Salus_V5.ps1')
try {
    Assert-SalusDocker
    $c = Get-SalusWorkContext
    Assert-SalusTestConfig -Context $c
    Invoke-SalusCompose -Context $c -Arguments @('down','--remove-orphans')
    Write-Host "Arrestati solo i container di $($c.ComposeName). Volumi e dati conservati."
}
catch { Write-Error $_.Exception.Message; exit 1 }
