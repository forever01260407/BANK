# Start the demo server with the mock LLM (LLM_BACKEND=mock, no Bedrock calls).
# Usage: powershell -NoProfile -ExecutionPolicy Bypass -File scripts\run_mock_lan.ps1 [-Lan] [-Port 8000]
#   -Lan: bind 0.0.0.0 so phones on the same Wi-Fi can connect (set DEMO_PASSWORD in .env).
# Reads only DEMO_PASSWORD from .env; the password is never printed.
# Keep this file ASCII-only: Windows PowerShell 5.1 reads it with the ANSI code page.
param(
    [switch]$Lan,
    [int]$Port = 8000
)

Set-Location (Split-Path $PSScriptRoot -Parent)

if (Test-Path .env) {
    Get-Content .env -Encoding UTF8 | ForEach-Object {
        if ($_ -match '^\s*DEMO_PASSWORD\s*=\s*(.*)$') {
            $value = $Matches[1].Trim()
            if ($value) { $env:DEMO_PASSWORD = $value }
        }
    }
}
$env:LLM_BACKEND = 'mock'

function Has([string]$name) { [bool][Environment]::GetEnvironmentVariable($name, 'Process') }

Write-Host 'LLM: Mock (no Bedrock requests)'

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
