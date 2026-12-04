# Installs IsletSetup.exe, checks every change it makes, uninstalls it and checks that they are gone.
# It really changes this user's agents, PATH and startup, so it only runs on a throwaway machine.
param([Parameter(Mandatory = $true)][string]$Setup)
$ErrorActionPreference = "Stop"
if ($env:CI -ne "true") { throw "This changes your own settings. It is meant for CI only." }

$app = "$env:LOCALAPPDATA\Programs\Islet"
$claude = "$env:USERPROFILE\.claude\settings.json"
$codex = "$env:USERPROFILE\.codex\hooks.json"
$opencode = "$env:USERPROFILE\.config\opencode\plugins\islet.js"
$menu = "$env:APPDATA\Microsoft\Windows\Start Menu\Programs\Islet.lnk"
$script:failed = 0

function Test-That([string]$Name, [bool]$Ok) {
    Write-Output "$(if ($Ok) { 'PASS' } else { $script:failed++; 'FAIL' }) $Name"
}
function Get-UserPath { [string](Get-Item HKCU:\Environment).GetValue("Path", "", "DoNotExpandEnvironmentNames") }
function Get-Startup { (Get-Item HKCU:\Software\Microsoft\Windows\CurrentVersion\Run -ErrorAction SilentlyContinue).GetValue("Islet") }
function Wait-Until([scriptblock]$Check, [int]$Seconds = 60) {
    $end = (Get-Date).AddSeconds($Seconds)
    while ((Get-Date) -lt $end) { if (& $Check) { return $true }; Start-Sleep -Milliseconds 500 }
    return $false
}

# Settings someone already has, which must survive both ways.
New-Item -ItemType Directory -Force (Split-Path $claude) | Out-Null
$mine = '{"theme":"dark","hooks":{"Stop":[{"hooks":[{"type":"command","command":"my-own-hook"}]}]}}'
[IO.File]::WriteAllText($claude, $mine)
$path = Get-UserPath

$p = Start-Process (Resolve-Path $Setup) -ArgumentList "/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART", '/TASKS="claude,codex,opencode,startup"' -PassThru -Wait
Test-That "setup succeeds" ($p.ExitCode -eq 0)
Test-That "programs are there" ((Test-Path "$app\isletw.exe") -and (Test-Path "$app\islet-hook.exe"))
$text = [IO.File]::ReadAllText($claude)
Test-That "Claude Code is connected and keeps its own hook" ($text.Contains("islet-hook.exe") -and $text.Contains("my-own-hook") -and $text.Contains("dark"))
Test-That "Codex and OpenCode are connected" ((Test-Path $codex) -and (Test-Path $opencode))
Test-That "PATH gained one folder" ((Get-UserPath).Split(";") -contains $app)
Test-That "starts at login" ([string](Get-Startup) -like "*isletw.exe*")
Test-That "menu entry" (Test-Path $menu)
$info = (Get-Item "$app\isletw.exe").VersionInfo
Test-That "programs say what they are" ($info.ProductName -eq "Islet" -and $info.ProductVersion)

Start-Process "$app\isletw.exe"
Test-That "the island runs" (Wait-Until { (& "$app\islet.exe" doctor) -match "Islet running\s+yes" } 40)

Start-Process "$app\unins000.exe" -ArgumentList "/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART" -Wait
Test-That "the program folder is gone" (Wait-Until { -not (Test-Path $app) })
Test-That "the island was closed" (-not (Get-Process isletw -ErrorAction SilentlyContinue))
$after = [IO.File]::ReadAllText($claude) | ConvertFrom-Json | ConvertTo-Json -Depth 20 -Compress
Test-That "Claude Code's settings are as before" ($after -eq ($mine | ConvertFrom-Json | ConvertTo-Json -Depth 20 -Compress))
Test-That "Codex and OpenCode are clean" (-not (Test-Path $codex) -and -not (Test-Path $opencode))
Test-That "PATH is as before" ((Get-UserPath) -eq $path)
Test-That "no longer starts at login" (-not (Get-Startup))
Test-That "menu entry is gone" (Wait-Until { -not (Test-Path $menu) } 10)
Test-That "Islet's own data is gone" (-not (Test-Path "$env:LOCALAPPDATA\Islet"))
Get-ChildItem "$env:LOCALAPPDATA\Islet" -Recurse -Force -ErrorAction SilentlyContinue | Select-Object -First 15 | ForEach-Object { "     left: $($_.FullName) $($_.CreationTime.ToString('HH:mm:ss'))" }
Get-Process msedgewebview2, islet* -ErrorAction SilentlyContinue | ForEach-Object { "     running: $($_.ProcessName) $($_.StartTime.ToString('HH:mm:ss'))" }
exit $script:failed
