#Requires -Version 5.1
[CmdletBinding()]
param()
. (Join-Path $PSScriptRoot 'Common_Salus_V5.ps1')
try {
    Assert-SalusDocker
    $c = Get-SalusWorkContext
    if (Test-Path -LiteralPath $c.EnvPath) {
        Assert-SalusTestConfig -Context $c
        Write-Host 'Configurazione gia presente e completa: non rigenero le credenziali.'
    }
    else {
        if (Test-Path -LiteralPath $c.Private) {
            throw 'Cartella privata gia esistente ma configurazione assente: controllo manuale necessario, non sovrascrivo segreti.'
        }
        [void](New-Item -ItemType Directory -Path $c.Secrets -Force)
        try {
            $acl = Get-Acl -LiteralPath $c.Private
            $acl.SetAccessRuleProtection($true, $false)
            $currentUser = [System.Security.Principal.WindowsIdentity]::GetCurrent().Name
            $rule = New-Object System.Security.AccessControl.FileSystemAccessRule($currentUser,'FullControl','ContainerInherit,ObjectInherit','None','Allow')
            $acl.SetAccessRule($rule)
            $systemRule = New-Object System.Security.AccessControl.FileSystemAccessRule('NT AUTHORITY\SYSTEM','FullControl','ContainerInherit,ObjectInherit','None','Allow')
            $acl.SetAccessRule($systemRule)
            Set-Acl -LiteralPath $c.Private -AclObject $acl
        }
        catch { throw 'Impossibile restringere i permessi della cartella dei segreti: setup interrotto.' }
        $rng = [System.Security.Cryptography.RandomNumberGenerator]::Create()
        function New-HexSecret {
            param([int]$ByteCount)
            $a = New-Object byte[] $ByteCount
            $rng.GetBytes($a)
            return ([BitConverter]::ToString($a)).Replace('-','').ToLowerInvariant()
        }
        $encoding = New-Object System.Text.UTF8Encoding($false)
        $owner = New-HexSecret 32
        $runtime = New-HexSecret 32
        $audit = New-HexSecret 32
        $throttle = New-HexSecret 32
        $testPassword = New-HexSecret 32
        $urlOwner = "postgresql+psycopg://salus_owner_work:$owner@postgres:5432/salus_test_work"
        $urlRuntime = "postgresql+psycopg://salus_app_work:$runtime@postgres:5432/salus_test_work"
        $secrets = @{
            'postgres_password' = $owner
            'runtime_password' = $runtime
            'migration_database_url' = $urlOwner
            'runtime_database_url' = $urlRuntime
            'audit_hmac_key' = $audit
            'throttle_hmac_key' = $throttle
            'work_test_password' = $testPassword
        }
        foreach ($key in $secrets.Keys) {
            [IO.File]::WriteAllText((Join-Path $c.Secrets $key), $secrets[$key], $encoding)
        }
        $rng.Dispose()
        $relativeSecrets = '../' + (Split-Path $c.Private -Leaf) + '/secrets/'
        $envLines = @(
            'SALUS_APP_ENV=test',
            'SALUS_TEST_DATABASE=1',
            'SALUS_DATABASE_NAME=salus_test_work',
            'SALUS_POSTGRES_USER=salus_owner_work',
            'SALUS_RUNTIME_USER=salus_app_work',
            ("SALUS_IMAGE_TAG=work-" + $c.ComposeName.Replace('salus-v5-work-','')),
            'SALUS_FRONTEND_PORT=127.0.0.1:18080',
            'SALUS_TRUSTED_ORIGINS=http://127.0.0.1:18080,http://localhost:18080',
            'SALUS_TRUSTED_PROXIES=dns:frontend',
            ("SALUS_POSTGRES_PASSWORD_FILE=" + $relativeSecrets + "postgres_password"),
            ("SALUS_RUNTIME_PASSWORD_FILE=" + $relativeSecrets + "runtime_password"),
            ("SALUS_MIGRATION_DATABASE_URL_FILE=" + $relativeSecrets + "migration_database_url"),
            ("SALUS_RUNTIME_DATABASE_URL_FILE=" + $relativeSecrets + "runtime_database_url"),
            ("SALUS_AUDIT_HMAC_KEY_FILE=" + $relativeSecrets + "audit_hmac_key"),
            ("SALUS_THROTTLE_HMAC_KEY_FILE=" + $relativeSecrets + "throttle_hmac_key"),
            ("SALUS_TEST_USER_PASSWORD_FILE=" + $relativeSecrets + "work_test_password")
        )
        [IO.File]::WriteAllText($c.EnvPath, ($envLines -join "`n") + "`n", $encoding)
    }
    Assert-SalusTestConfig -Context $c
    Invoke-SalusCompose -Context $c -Arguments @('config','--quiet')
    Write-Host "Setup completato. Progetto Docker isolato: $($c.ComposeName)"
    Write-Host 'Avvio: .\Avvia_Salus_V5.ps1'
    Write-Host "Segreti locali: $($c.Private) (FUORI dalla cartella del progetto)."
}
catch { Write-Error $_.Exception.Message; exit 1 }
