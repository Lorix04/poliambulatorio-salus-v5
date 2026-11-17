# Helper interno: usare gli script principali dalla cartella del progetto.
Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'

function Get-SalusWorkContext {
    $root = [System.IO.Path]::GetFullPath($PSScriptRoot)
    $sha = [System.Security.Cryptography.SHA256]::Create()
    try { $bytes = $sha.ComputeHash([System.Text.Encoding]::UTF8.GetBytes($root.ToLowerInvariant())) }
    finally { $sha.Dispose() }
    $suffix = ([BitConverter]::ToString($bytes).Replace('-', '').Substring(0, 10)).ToLowerInvariant()
    $siblingName = (Split-Path $root -Leaf) + '_private'
    $private = Join-Path (Split-Path $root -Parent) $siblingName
    return [pscustomobject]@{
        Root = $root
        Private = $private
        Secrets = (Join-Path $private 'secrets')
        EnvPath = (Join-Path $root '.env.work.local')
        ComposeName = "salus-v5-work-$suffix"
    }
}

function Assert-SalusDocker {
    if (-not (Get-Command docker -ErrorAction SilentlyContinue)) {
        throw 'Docker non trovato. Installare Docker Desktop, avviarlo e riprovare.'
    }
    & docker info --format '{{.ServerVersion}}' *> $null
    if ($LASTEXITCODE -ne 0) { throw 'Motore Docker Desktop non raggiungibile.' }
    & docker compose version *> $null
    if ($LASTEXITCODE -ne 0) { throw 'Docker Compose v2 non disponibile.' }
}

function Assert-SalusTestConfig {
    param([pscustomobject]$Context)
    if (-not (Test-Path -LiteralPath $Context.EnvPath -PathType Leaf)) {
        throw 'Configurazione test assente. Eseguire prima .\Setup_Salus_V5.ps1'
    }
    $raw = [IO.File]::ReadAllText($Context.EnvPath)
    foreach ($line in @('SALUS_APP_ENV=test', 'SALUS_TEST_DATABASE=1', 'SALUS_DATABASE_NAME=salus_test_work')) {
        if (-not (($raw -split "`n") | Where-Object { $_.Trim() -ceq $line })) {
            throw "Configurazione non sicura: manca il vincolo '$line'"
        }
    }
    $expected = @('postgres_password', 'runtime_password', 'migration_database_url',
                  'runtime_database_url', 'audit_hmac_key', 'throttle_hmac_key', 'work_test_password')
    foreach ($file in $expected) {
        if (-not (Test-Path -LiteralPath (Join-Path $Context.Secrets $file) -PathType Leaf)) {
            throw "File segreto mancante: $file. Non rigenerarlo senza controllare i volumi esistenti."
        }
    }
}

function Invoke-SalusCompose {
    param([pscustomobject]$Context, [string[]]$Arguments)
    Push-Location $Context.Root
    try {
        & docker compose --env-file $Context.EnvPath -p $Context.ComposeName `
            -f (Join-Path $Context.Root 'compose.v2.yml') `
            -f (Join-Path $Context.Root 'compose.work-test.yml') @Arguments
        if ($LASTEXITCODE -ne 0) { throw "Docker Compose ha restituito codice $LASTEXITCODE (comando: $($Arguments[0]))" }
    }
    finally { Pop-Location }
}
