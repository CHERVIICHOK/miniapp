#Requires -Version 5.1
[CmdletBinding(DefaultParameterSetName = 'Deploy')]
param(
    [Parameter(Mandatory, ParameterSetName = 'Deploy')]
    [ValidatePattern('^[a-z0-9][a-zA-Z0-9./:_@-]+$')]
    [string] $Image,

    [Parameter(Mandatory, ParameterSetName = 'Rollback')]
    [switch] $Rollback
)

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'
$PSNativeCommandUseErrorActionPreference = $false
$timer = [Diagnostics.Stopwatch]::StartNew()
$healthUrl = 'http://127.0.0.1:8094/api/health'
$runtime = Join-Path $PSScriptRoot '../../.runtime/lab3-rollback'
$null = New-Item -ItemType Directory -Force -Path $runtime
$runtime = (Resolve-Path -LiteralPath $runtime).Path
$statePath = Join-Path $runtime 'releases.json'
$envPath = Join-Path $runtime 'compose.env'
$composeFile = Join-Path $PSScriptRoot 'compose.yml'

function Invoke-Docker {
    $ErrorActionPreference = 'Continue'
    & docker @args
    if ($LASTEXITCODE -ne 0) {
        throw "docker $($args -join ' ') failed (exit $LASTEXITCODE)."
    }
}

function Invoke-Compose {
    Invoke-Docker compose -p miniapp-lr3-rollback -f $composeFile --env-file $envPath @args
}

function Save-Releases {
    $pending = "$statePath.tmp"
    [IO.File]::WriteAllText($pending, (ConvertTo-Json -InputObject $releases -Depth 3))
    if ([IO.File]::Exists($statePath)) {
        [IO.File]::Replace($pending, $statePath, [NullString]::Value)
    } else {
        [IO.File]::Move($pending, $statePath)
    }
}

function Wait-ForHealth {
    $deadline = [Diagnostics.Stopwatch]::StartNew()
    do {
        if (Invoke-Docker ps -a --filter 'name=^/miniapp-lr3-rollback-app-1$' --filter status=exited -q) {
            Invoke-Docker logs --tail 10 miniapp-lr3-rollback-app-1
            throw 'App container exited. See docker ps -a for its exit code.'
        }

        try {
            $response = Invoke-WebRequest -Uri $healthUrl -UseBasicParsing -TimeoutSec 2
            if ($response.StatusCode -eq 200) {
                $health = $response.Content | ConvertFrom-Json -ErrorAction Stop
                if ($health.status -eq 'ok' -and $health.database -eq 'postgresql' -and $health.mode -eq 'compose') {
                    return $response.Content
                }
            }
        } catch {
            # The application may still be starting.
        }
        Start-Sleep -Milliseconds 250
    } while ($deadline.Elapsed.TotalSeconds -lt 45)
    throw "No successful health response from $healthUrl within 45 seconds."
}

$oldImage = $env:LR3_ROLLBACK_IMAGE
$lock = [IO.File]::Open((Join-Path $runtime 'release.lock'), 'OpenOrCreate', 'ReadWrite', 'None')
try {
    $releases = [pscustomobject]@{ confirmed = $null; rollback = $null }
    if (Test-Path -LiteralPath $statePath) {
        $releases = Get-Content -Raw -Encoding UTF8 -LiteralPath $statePath | ConvertFrom-Json
    }

    if ($Rollback) {
        $target = $releases.rollback
        if (-not $target) { throw 'No verified release is saved for rollback.' }
    } else {
        $target = [pscustomobject]@{ image = $Image }
    }

    $pinned = $target.image -match '@sha256:[a-f0-9]{64}$'
    $pull = 'never'
    if ($pinned) { $pull = 'missing' }
    if ($Rollback -and -not $pinned) { throw 'Rollback requires a saved image digest.' }
    $env:LR3_ROLLBACK_IMAGE = $target.image

    if (-not (Test-Path -LiteralPath $envPath)) {
        $password = [Guid]::NewGuid().ToString('N')
        [IO.File]::WriteAllText($envPath, "LR3_ROLLBACK_DB_PASSWORD=$password`n")
    }

    if ($Rollback) {
        Write-Host "Rolling back to $($target.image)"
    } else {
        Invoke-Compose up -d --wait --wait-timeout 60 db
        if ($releases.confirmed -and $releases.confirmed.image -ne $target.image) {
            $releases.rollback = $releases.confirmed
            Save-Releases
        }
        Write-Host "Deploying $($target.image)"
    }

    Invoke-Compose up -d --no-deps --pull $pull app
    $body = Wait-ForHealth
    $timer.Stop()
    if ($pinned) {
        $releases.confirmed = [pscustomobject]@{ image = $target.image }
        Save-Releases
    }

    Write-Output "Image: $($target.image)"
    Write-Output 'HTTP 200'
    Write-Output $body
    if ($Rollback) {
        $seconds = $timer.Elapsed.TotalSeconds.ToString('0.000', [Globalization.CultureInfo]::InvariantCulture)
        Write-Output "Rollback to HTTP 200: ${seconds} s"
    }
} finally {
    $env:LR3_ROLLBACK_IMAGE = $oldImage
    $lock.Dispose()
}
