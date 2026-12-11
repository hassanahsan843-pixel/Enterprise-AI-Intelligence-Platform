<#
.SYNOPSIS
  Developer task runner for Windows. Mirrors the Makefile.
.EXAMPLE
  .\dev.ps1 up
#>
param(
    [Parameter(Position = 0)]
    [ValidateSet('up', 'down', 'logs', 'ps', 'test', 'lint', 'typecheck', 'fmt', 'smoke', 'migrate', 'seed', 'openapi', 'eval', 'e2e')]
    [string]$Task = 'ps'
)

$ErrorActionPreference = 'Stop'
Set-Location $PSScriptRoot

function Invoke-Step {
    param([string[]]$Command)
    & $Command[0] $Command[1..($Command.Length - 1)]
    if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
}

function Invoke-Tool {
    param([string]$Service, [string]$Script)
    Invoke-Step @('docker', 'compose', 'run', '--rm', '--build', '--no-deps', $Service, 'sh', '-c', $Script)
}

switch ($Task) {
    'up' { Invoke-Step @('docker', 'compose', 'up', '-d', '--build', '--wait') }
    'down' { Invoke-Step @('docker', 'compose', 'down') }
    'logs' { Invoke-Step @('docker', 'compose', 'logs', '-f', '--tail=100') }
    'ps' { Invoke-Step @('docker', 'compose', 'ps') }
    'test' {
        # Integration tests need PostgreSQL, so dependencies are started.
        Invoke-Step @('docker', 'compose', 'run', '--rm', '--build', 'backend-tools', 'python', '-m', 'pytest', '-p', 'no:cacheprovider')
        Invoke-Tool model-server-tools 'python -m pytest -p no:cacheprovider'
    }
    'lint' {
        Invoke-Tool backend-tools 'python -m ruff check . && python -m ruff format --check .'
        Invoke-Tool frontend-tools 'pnpm lint'
    }
    'typecheck' {
        Invoke-Tool backend-tools 'python -m mypy'
        Invoke-Tool frontend-tools 'pnpm typecheck'
    }
    'fmt' {
        Invoke-Step @('uvx', 'ruff', 'format', 'backend', 'services/model-server')
        Invoke-Step @('uvx', 'ruff', 'check', '--fix', 'backend', 'services/model-server')
    }
    'migrate' { Invoke-Step @('docker', 'compose', 'run', '--rm', '--build', 'migrate') }
    'seed' { Invoke-Step @('docker', 'compose', 'run', '--rm', 'seed') }
    'openapi' {
        Invoke-Step @('docker', 'compose', 'run', '--rm', '--build', '--no-deps',
            '-v', "$PSScriptRoot/docs:/docs", 'backend-tools', 'sh', '-c',
            'python -m app.cli.export_openapi /docs/api/openapi.json && python -m app.cli.export_erd /docs/architecture/erd.md')
    }
    'eval'  { Invoke-Step @('docker', 'compose', 'run', '--rm', '--build', '-e', 'EAP_EVAL=1', 'backend-tools', 'python', '-m', 'pytest', '-p', 'no:cacheprovider', '-s', 'tests/integration/test_retrieval_eval.py') }
    'e2e'   {
        # Browser tests with a scripted model. Puts the normal model settings back afterwards.
        $env:E2E_TENANT = "e2e-$([DateTimeOffset]::UtcNow.ToUnixTimeSeconds())"
        $e2e = @('docker', 'compose', '-f', 'docker-compose.yml', '-f', 'docker-compose.e2e.yml')
        try {
            Invoke-Step ($e2e + @('up', '-d', '--build', '--wait'))
            Invoke-Step ($e2e + @('run', '--rm', 'seed', 'python', '-m', 'app.cli.e2e_seed', $env:E2E_TENANT))
            Invoke-Step ($e2e + @('run', '--rm', '--build', 'e2e'))
        }
        finally {
            Invoke-Step ($e2e + @('stop', 'fake-llm'))
            Invoke-Step @('docker', 'compose', 'up', '-d', '--wait')
        }
    }
    'smoke' { Invoke-Step @('docker', 'compose', 'exec', '-T', 'backend-api', 'python', '-m', 'app.cli.smoke') }
}
