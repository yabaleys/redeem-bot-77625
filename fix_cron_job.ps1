# Fix cron-job.org job after a GitHub username change.
# Patches the existing job to use the username-independent numeric repo id URL.
# Usage: powershell -ExecutionPolicy Bypass -File .\fix_cron_job.ps1
# Prompts for the cron-job.org API key (hidden). ASCII-only for Windows PowerShell 5.1.
$ErrorActionPreference = "Stop"
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8

$secure = Read-Host "Paste cron-job.org API key (input hidden)" -AsSecureString
$key = [System.Runtime.InteropServices.Marshal]::PtrToStringAuto(
    [System.Runtime.InteropServices.Marshal]::SecureStringToBSTR($secure))
if ([string]::IsNullOrWhiteSpace($key)) { throw "API key is empty" }

$gh = "C:\Program Files\GitHub CLI\gh.exe"
$ghToken = (& $gh auth token 2>&1).Trim()
if (-not $ghToken -or $ghToken -like "*error*") { throw "gh auth token failed: $ghToken" }

# Resolve numeric repo id via the currently logged-in account (survives rename).
$me = (& $gh api user --jq '.login' 2>&1).Trim()
$repoId = (& $gh api "repos/$me/redeem-bot-77625" --jq '.id' 2>&1).Trim()
if (-not $repoId -or $repoId -notmatch '^\d+$') { throw "Cannot resolve repo id: $repoId" }
$wfId = "440388523"
$dispatchUrl = "https://api.github.com/repositories/$repoId/actions/workflows/$wfId/dispatches"
Write-Output ("New URL: " + $dispatchUrl)

$cronHeaders = @{ "Authorization" = "Bearer $key"; "Content-Type" = "application/json" }
$ghHeaders = @{
    "Authorization"        = "Bearer $ghToken"
    "Accept"               = "application/vnd.github+json"
    "X-GitHub-Api-Version" = "2022-11-28"
    "Content-Type"         = "application/json"
}
$jobId = 9005874
$payload = @{
    job = @{
        url           = $dispatchUrl
        enabled       = $true
        requestMethod = 1
        schedule      = @{
            timezone  = "UTC"
            minutes   = @(-1)
            hours     = @(-1)
            mdays     = @(-1)
            months    = @(-1)
            wdays     = @(-1)
            expiresAt = 0
        }
        extendedData  = @{
            headers = $ghHeaders
            body    = '{"ref":"master"}'
        }
    }
} | ConvertTo-Json -Depth 12

try {
    $r = Invoke-WebRequest -Uri "https://api.cron-job.org/jobs/$jobId" -Method PATCH -Headers $cronHeaders -Body $payload -UseBasicParsing -ErrorAction Stop
    Write-Output ("PATCH HTTP " + [int]$r.StatusCode + " (200=OK)")
} catch {
    $st = 0
    if ($_.Exception.Response) { $st = [int]$_.Exception.Response.StatusCode }
    Write-Output ("PATCH failed HTTP " + $st + " :: " + $_.Exception.Message)
    if ($st -ne 404) { throw $_ }
    Write-Output "Job not found - creating a replacement."
    $create = @{ job = @{ url = $dispatchUrl; enabled = $true; title = "77625 redeem - every minute"; saveResponses = $true; requestMethod = 1; schedule = @{ timezone = "UTC"; minutes = @(-1); hours = @(-1); mdays = @(-1); months = @(-1); wdays = @(-1); expiresAt = 0 }; extendedData = @{ headers = $ghHeaders; body = '{"ref":"master"}' } } } | ConvertTo-Json -Depth 12
    $c = Invoke-WebRequest -Uri "https://api.cron-job.org/jobs" -Method PUT -Headers $cronHeaders -Body $create -UseBasicParsing -ErrorAction Stop
    Write-Output ("CREATE HTTP " + [int]$c.StatusCode + " :: " + $c.Content)
}

$d = Invoke-WebRequest -Uri "https://api.cron-job.org/jobs/$jobId" -Method GET -Headers $cronHeaders -UseBasicParsing -ErrorAction SilentlyContinue
if ($d) {
    $j = ($d.Content | ConvertFrom-Json).jobDetails
    Write-Output ("Read back url     = " + $j.url)
    Write-Output ("Read back enabled = " + $j.enabled)
}

# One live dispatch to prove the new URL works.
$t = Invoke-WebRequest -Uri $dispatchUrl -Method POST -Headers $ghHeaders -Body '{"ref":"master"}' -UseBasicParsing -ErrorAction Stop
Write-Output ("Live dispatch HTTP " + [int]$t.StatusCode + " (204=OK)")
