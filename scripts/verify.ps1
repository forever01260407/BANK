# Run all checks once; results go to logs/verify.txt (UTF-8). Keep this file ASCII-only.
# Usage: powershell -NoProfile -ExecutionPolicy Bypass -File scripts\verify.ps1
$ErrorActionPreference = 'Continue'
Set-Location (Split-Path $PSScriptRoot -Parent)
New-Item -ItemType Directory -Force logs | Out-Null

$log = Join-Path (Get-Location) 'logs\verify.txt'
$py = '.\.venv\Scripts\python.exe'
$utf8 = New-Object System.Text.UTF8Encoding $false
$env:PYTHONIOENCODING = 'utf-8'
$env:PYTHONUTF8 = '1'
[Console]::OutputEncoding = $utf8

function Write-Log([string]$text) {
    [System.IO.File]::AppendAllText($log, $text + "`n", $utf8)
}

function Run-Step([string]$title, [scriptblock]$block) {
    Write-Log "===== $title ====="
    $out = & $block 2>&1 | ForEach-Object { "$_" } | Out-String -Width 300
    Write-Log $out.TrimEnd()
    Write-Log "[$title] exit=$LASTEXITCODE"
    Write-Log ''
}

[System.IO.File]::WriteAllText($log, "verify started $(Get-Date -Format s)`n`n", $utf8)

$before = (Get-FileHash data\*.json | ForEach-Object Hash) -join ','
Run-Step 'generate_data' { & $py scripts\generate_data.py }
$after = (Get-FileHash data\*.json | ForEach-Object Hash) -join ','
Write-Log "DATA_UNCHANGED=$($before -eq $after)"
Write-Log ''

Run-Step 'check_secrets' { & $py scripts\check_secrets.py }
Run-Step 'datetime.now in app/' { $hits = Get-ChildItem app -Recurse -Filter *.py | Select-String -Pattern 'datetime\.now|datetime\.utcnow|time\.time\(' ; if ($hits) { $hits | ForEach-Object { "$($_.Path):$($_.LineNumber): $($_.Line)" } } else { 'none' } }
Run-Step 'pytest' { & $py -m pytest -q -p no:cacheprovider --tb=short -rf }

Write-Log "verify finished $(Get-Date -Format s)"
Write-Log 'ALL_DONE'
