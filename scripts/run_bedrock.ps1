# Load .env, then start the demo server with real Bedrock.
# Usage: powershell -NoProfile -ExecutionPolicy Bypass -File scripts\run_bedrock.ps1 [-Lan] [-Port 8000]
#   -Lan: bind 0.0.0.0 so phones on the same Wi-Fi can connect (set DEMO_PASSWORD in .env).
# Keys and password stay in this process's environment only; never printed or written to files.
# Keep this file ASCII-only: Windows PowerShell 5.1 reads it with the ANSI code page.
param(
    [switch]$Lan,
    [int]$Port = 8000
)

Set-Location (Split-Path $PSScriptRoot -Parent)

if (-not (Test-Path .env)) {
    Write-Host 'ERROR: .env not found. Copy .env.example to .env and fill in the keys.'
    exit 1
}

Get-Content .env -Encoding UTF8 | ForEach-Object {
    if ($_ -match '^\s*([A-Za-z_][A-Za-z0-9_]*)\s*=\s*(.*)$') {
        $name = $Matches[1]
        $value = $Matches[2].Trim()
        if ($value) { Set-Item -Path ("env:" + $name) -Value $value }
    }
}
$env:LLM_BACKEND = 'bedrock'

function Has([string]$name) { [bool][Environment]::GetEnvironmentVariable($name, 'Process') }

if (-not (Has 'BEDROCK_MODEL_ID')) {
    Write-Host 'ERROR: BEDROCK_MODEL_ID in .env is empty.'
    exit 1
}
if (Has 'AWS_BEARER_TOKEN_BEDROCK') {
    Write-Host 'Auth: Bedrock API key (AWS_BEARER_TOKEN_BEDROCK)'
} elseif ((Has 'AWS_ACCESS_KEY_ID') -and (Has 'AWS_SECRET_ACCESS_KEY')) {
    Write-Host 'Auth: IAM access keys'
} else {
    Write-Host 'ERROR: fill AWS_BEARER_TOKEN_BEDROCK in .env (or the three AWS_* keys).'
    exit 1
}

Write-Host ('Model: ' + $env:BEDROCK_MODEL_ID + '  (keys loaded, not shown)')

$bindHost = '127.0.0.1'
if ($Lan) {
    $bindHost = '0.0.0.0'
    $ips = @()
    try {
        $ips = @(Get-NetIPAddress -AddressFamily IPv4 -ErrorAction Stop |
            Where-Object { $_.IPAddress -notlike '127.*' -and $_.IPAddress -notlike '169.254.*' } |
            ForEach-Object { $_.IPAddress })
    } catch {
        $ips = @()
    }
    Write-Host 'LAN mode: phones and teammates on the same Wi-Fi can open:'
    if ($ips.Count -gt 0) {
        foreach ($ip in $ips) {
            Write-Host ('  http://' + $ip + ':' + $Port + '/        (desktop demo)')
            Write-Host ('  http://' + $ip + ':' + $Port + '/phone   (phone app)')
            Write-Host ('  http://' + $ip + ':' + $Port + '/backoffice   (back office)')
        }
    } else {
        Write-Host ('  http://<this-PC-IP>:' + $Port + '/phone   (find the IP with ipconfig)')
    }
    Write-Host 'If the phone cannot connect, allow Python in Windows Firewall (Private network).'
    if (-not (Has 'DEMO_PASSWORD')) {
        Write-Host 'WARNING: DEMO_PASSWORD is empty. Anyone on this network can open the demo. Set DEMO_PASSWORD in .env.'
    } else {
        Write-Host 'Password protection: on (DEMO_PASSWORD set, not shown). Any user name works.'
    }
} else {
    Write-Host ('Open http://127.0.0.1:' + $Port + '/  (also /phone and /backoffice)')
}
Write-Host 'Press Ctrl+C to stop.'
& .\.venv\Scripts\python.exe -m uvicorn app.main:app --host $bindHost --port $Port
