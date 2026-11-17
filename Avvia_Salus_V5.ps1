#Requires -Version 5.1
[CmdletBinding()]
param([switch]$SenzaDatiSintetici)
. (Join-Path $PSScriptRoot 'Common_Salus_V5.ps1')
try {
    Assert-SalusDocker
    $c = Get-SalusWorkContext
    Assert-SalusTestConfig -Context $c
    Invoke-SalusCompose -Context $c -Arguments @('config','--quiet')
    Invoke-SalusCompose -Context $c -Arguments @('up','-d','--build','postgres','migrate','web','worker','frontend')
    if (-not $SenzaDatiSintetici) {
        Invoke-SalusCompose -Context $c -Arguments @('--profile','seed','run','--rm','seed-test-users')
    }
    Write-Host 'Avvio richiesto. Verificare lo stato reale con .\Verifica_Salus_V5.ps1'
    Write-Host 'Browser: http://127.0.0.1:18080'
}
catch { Write-Error $_.Exception.Message; exit 1 }
