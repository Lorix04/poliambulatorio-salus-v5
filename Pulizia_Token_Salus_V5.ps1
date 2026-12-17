#Requires -Version 5.1
# C08.1 OT-01: esecuzione giornaliera della pulizia dei token operativi. PREDISPOSTA, NON PIANIFICATA.
# Senza -Apply conta soltanto. Procedura, pianificazione e avvisi: docs/v2/operations-plan.md, 'Esecuzione giornaliera'.
[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)][string]$LogDirectory,
    [string]$TargetDatabase = 'salus_test_work',
    [switch]$Apply
)
. (Join-Path $PSScriptRoot 'Common_Salus_V5.ps1')
$code = 1
$id = [Guid]::NewGuid().ToString()
try {
    $logs = [System.IO.Path]::GetFullPath($LogDirectory)
    $c = Get-SalusWorkContext
    foreach ($reserved in $c.Root, $c.Private) {
        # dentro, uguale o sopra: la cartella e' montata in scrittura nel container
        $a = $logs.TrimEnd('\') + '\'; $b = $reserved.TrimEnd('\') + '\'
        if ($a.StartsWith($b, [StringComparison]::OrdinalIgnoreCase) -or $b.StartsWith($a, [StringComparison]::OrdinalIgnoreCase)) {
            throw 'La cartella dei log deve stare fuori dal progetto e dalla cartella dei segreti.'
        }
    }
    New-Item -ItemType Directory -Force -Path (Join-Path $logs 'notices') | Out-Null
    if ([TimeZoneInfo]::Local.Id -ne 'W. Europe Standard Time') { throw "Il fuso del computer non e' quello di Roma: $([TimeZoneInfo]::Local.Id)" }
    Assert-SalusDocker
    Assert-SalusTestConfig -Context $c
    # Compose preferisce le variabili della shell al file appena controllato: non devono cambiare ambiente, database o credenziale.
    foreach ($name in 'SALUS_APP_ENV', 'SALUS_TEST_DATABASE', 'SALUS_DATABASE_NAME', 'SALUS_MIGRATION_DATABASE_URL_FILE') {
        if (Test-Path -LiteralPath "Env:$name") { Remove-Item -LiteralPath "Env:$name" }
    }
    $env:SALUS_RETENTION_LOG_DIRECTORY = $logs
    $env:SALUS_RETENTION_NETWORK = "$($c.ComposeName)_backend"
    $run = @('--profile', 'retention', 'run', '--rm', '-T')
    if ($Apply) { $run += @('-e', "SALUS_RETENTION_CONFIRM=$TargetDatabase") }
    $run += @('token-retention', 'python', '-m', 'app.v2.operations.retention_job', '--environment', 'test',
              '--target-database', $TargetDatabase, '--log-directory', '/var/log/salus-retention', '--run-id', $id)
    if ($Apply) { $run += '--apply' }
    # Compose scrive l'avanzamento su stderr: con 'Stop' e stderr rediretto PowerShell 5.1 lo tratterebbe come un errore.
    $ErrorActionPreference = 'Continue'
    Push-Location $c.Root
    try {
        & docker compose --env-file $c.EnvPath -p "$($c.ComposeName)-retention" -f compose.retention.yml @run
        $code = $LASTEXITCODE
    }
    finally { Pop-Location; $ErrorActionPreference = 'Stop' }
    # Codici del job: 0 riuscito, 3 e 4 incompleto, 1 e 2 non riuscito. Il job scrive log e avviso da se'; se non ha scritto la riga
    # finale (immagine senza il comando, container fermato, disco pieno), l'avviso lo scrive il blocco catch.
    $log = Join-Path $logs 'token-retention.jsonl'
    $ended = (Test-Path -LiteralPath $log) -and
             @(Get-Content -LiteralPath $log -Tail 50 | Where-Object { $_ -match '"retention_job_finished"' -and $_ -match $id -and $_ -match "`"exit_code`": $code," })
    if (-not $ended) { throw "Il job non si e' concluso (codice $code)." }
}
catch {
    # Nessuno ha potuto scrivere l'avviso: lo scrive questo script.
    $code = 1
    $at = [DateTime]::UtcNow
    $notice = [ordered]@{ recipient = 'TECHNICAL_ADMINISTRATOR'; result = 'FAILURE'; outcome = 'NOT_COMPLETED'; at = $at.ToString('o')
                          database = $TargetDatabase; message = "La pulizia dei token operativi non si e' conclusa. $($_.Exception.Message)" } | ConvertTo-Json -Compress
    try { [IO.File]::WriteAllText((Join-Path (Join-Path $logs 'notices') ($at.ToString('yyyyMMddTHHmmssZ') + '-not-completed.json')), $notice) }
    catch { [Console]::Error.WriteLine('Avviso non scritto: cartella dei log non disponibile.') }
    [Console]::Error.WriteLine($_.Exception.Message)
}
exit $code
