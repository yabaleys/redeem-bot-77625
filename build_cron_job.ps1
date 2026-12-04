# Create a cron-job.org job that POSTs to the GitHub workflow dispatch API every minute.
# GitHub built-in schedule is not firing on this account, so an external timer drives it.
# Usage: powershell -ExecutionPolicy Bypass -File .\build_cron_job.ps1
# The script prompts for the cron-job.org API key (input is hidden).
# NOTE: ASCII-only on purpose. Windows PowerShell 5.1 reads BOM-less UTF-8 as ANSI
# and garbles non-ASCII characters, which breaks string parsing.
$ErrorActionPreference = "Stop"
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8

$secure = Read-Host "Paste cron-job.org API key (input hidden)" -AsSecureString
$CronJobApiKey = [System.Runtime.InteropServices.Marshal]::PtrToStringAuto(
    [System.Runtime.InteropServices.Marshal]::SecureStringToBSTR($secure))
if ([string]::IsNullOrWhiteSpace($CronJobApiKey)) { throw "API key is empty" }

$gh = "C:\Program Files\GitHub CLI\gh.exe"
$ghToken = (& $gh auth token 2>&1).Trim()
if (-not $ghToken -or $ghToken -like "*error*") { throw "gh auth token failed: $ghToken" }

$repo = "Mayrainyuedan/redeem-bot-77625"
$wfId = "440388523"
$dispatchUrl = "https://api.github.com/repos/$repo/actions/workflows/$wfId/dispatches"
$ghHeaders = @{
    "Authorization"        = "Bearer $ghToken"
    "Accept"               = "application/vnd.github+json"
    "X-GitHub-Api-Version" = "2022-11-28"
    "Content-Type"         = "application/json"
}
$body = '{"ref":"master"}'

# 1) Self-test dispatch (creates one harmless empty run; the script is idempotent).
$test = Invoke-WebRequest -Uri $dispatchUrl -Method POST -Headers $ghHeaders -Body $body -UseBasicParsing
Write-Output ("dispatch selftest HTTP " + [int]$test.StatusCode + " (204=OK)")

# 2) Create the every-minute cron job.
$cronHeaders = @{
    "Authorization" = "Bearer $CronJobApiKey"
    "Content-Type"  = "application/json"
}
$payload = @{
    job = @{
        url           = $dispatchUrl
        enabled       = $true
        title         = "77625 redeem - every minute"
        saveResponses = $true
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
            body    = $body
        }
    }
} | ConvertTo-Json -Depth 12

$resp = Invoke-WebRequest -Uri "https://api.cron-job.org/jobs" -Method PUT -Headers $cronHeaders -Body $payload -UseBasicParsing
Write-Output ("create cron job HTTP " + [int]$resp.StatusCode)
Write-Output $resp.Content
