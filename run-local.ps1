[CmdletBinding()]
param(
    [ValidateSet('Start', 'Prepare', 'Backup', 'Restore', 'CreateAdmin')]
    [string]$Action = 'Start',
    [string]$Config,
    [string]$EnvFile,
    [ValidateRange(1, 65535)]
    [int]$Port,
    [switch]$BehindProxy,
    [string]$Archive,
    [string]$Destination,
    [string]$Username = 'admin',
    [string]$DisplayName = 'Administrator'
)

$ErrorActionPreference = 'Stop'

function Invoke-Checked {
    param([string]$Program, [string[]]$Arguments)
    & $Program @Arguments
    if ($LASTEXITCODE -ne 0) {
        throw "$Program exited with code $LASTEXITCODE."
    }
}

Push-Location -LiteralPath $PSScriptRoot
try {
    $command = @('run', '--no-sync', '--extra', 'ocr')
    if ($EnvFile) {
        $command += @('--env-file', (Resolve-Path -LiteralPath $EnvFile).Path)
    } elseif (Test-Path -LiteralPath '.env' -PathType Leaf) {
        $command += @('--env-file', '.env')
    }
    $command += @('python', '-m', 'backend.local_run')
    if ($Config) { $command += @('--config', $Config) }
    switch ($Action) {
        'Start' {
            $serveArguments = @('serve')
            if ($PSBoundParameters.ContainsKey('Port')) { $serveArguments += @('--port', $Port) }
            if ($BehindProxy) { $serveArguments += '--behind-proxy' }
            Invoke-Checked uv ($command + $serveArguments)
        }
        'Prepare' {
            Get-Command pnpm -ErrorAction Stop | Out-Null
            Invoke-Checked uv @('sync', '--python', '3.12', '--managed-python', '--extra', 'ocr', '--frozen')
            Invoke-Checked uv ($command + @('prepare'))
        }
        'Backup' {
            if (-not $Archive) {
                New-Item -ItemType Directory -Path 'data/backups' -Force | Out-Null
                $Archive = 'data/backups/household-' + (Get-Date -Format 'yyyyMMdd-HHmmss-fff') + '.zip'
            }
            Invoke-Checked uv ($command + @('backup', '--output', $Archive))
        }
        'Restore' {
            if (-not $Archive -or -not $Destination) { throw 'Specify -Archive and -Destination.' }
            Invoke-Checked uv ($command + @('restore', '--archive', $Archive, '--destination', $Destination))
        }
        'CreateAdmin' {
            Invoke-Checked uv ($command + @('create-admin', '--username', $Username, '--display-name', $DisplayName))
        }
    }
}
finally {
    Pop-Location
}
