#Requires -Version 5.1
[CmdletBinding()]
param()
. (Join-Path $PSScriptRoot 'Common_Salus_V5.ps1')
try {
    Assert-SalusDocker
    $c = Get-SalusWorkContext
    Assert-SalusTestConfig -Context $c
    Invoke-SalusCompose -Context $c -Arguments @('ps')
    Invoke-SalusCompose -Context $c -Arguments @('exec','-T','postgres','pg_isready','-U','salus_owner_work','-d','salus_test_work')
    foreach ($path in @('/health','/ready','/')) {
        $url = 'http://127.0.0.1:18080' + $path
        $response = Invoke-WebRequest -Uri $url -UseBasicParsing -TimeoutSec 15
        if ([int]$response.StatusCode -ne 200) { throw "HTTP non OK: $url ($($response.StatusCode))" }
        Write-Host "PASS HTTP $path : $($response.StatusCode)"
    }
    # Auth check: non autorizzati must be rejected, not 2xx (except if route is not present).
    Invoke-SalusCompose -Context $c -Arguments @('exec','-T','web','python','-c',
       "import urllib.request,json; x=json.load(urllib.request.urlopen('http://127.0.0.1:8000/openapi.json')); assert '/api/v2/appointments/agenda' in x['paths'], 'Agenda endpoint missing'; print('PASS OpenAPI: Agenda endpoint exists')")
    Write-Host 'Verifiche smoke completate. Le autorizzazioni E2E vanno ancora collaudate con Work.'
}
catch { Write-Error $_.Exception.Message; exit 1 }
