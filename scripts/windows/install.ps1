# Installs the Jarvis desktop launcher for the current Windows user.
#   - copies jarvis.vbs and the pixel icon to %USERPROFILE%\Jarvis
#   - Desktop shortcut "Jarvis": opens Jarvis in its own app window
#   - Startup shortcut "Jarvis server": starts the server hidden at Windows login
#
# Run from a normal (non-admin) PowerShell:
#   powershell -NoProfile -ExecutionPolicy Bypass -File <repo>\scripts\windows\install.ps1
# Remove everything it made:
#   powershell -NoProfile -ExecutionPolicy Bypass -File <repo>\scripts\windows\install.ps1 -Uninstall
param([switch]$Uninstall)

$dest    = Join-Path $env:USERPROFILE 'Jarvis'
$desktop = [Environment]::GetFolderPath('Desktop')
$startup = [Environment]::GetFolderPath('Startup')
$appLink = Join-Path $desktop 'Jarvis.lnk'
$srvLink = Join-Path $startup 'Jarvis server.lnk'

if ($Uninstall) {
    foreach ($p in @($appLink, $srvLink, $dest)) {
        if (Test-Path $p) { Remove-Item $p -Recurse -Force; "removed $p" }
    }
    return
}

New-Item -ItemType Directory -Force $dest | Out-Null
# VBScript reads UTF-16 (or the ANSI code page), not UTF-8: re-encode so Korean text survives
$vbs = Get-Content -Raw -Encoding UTF8 (Join-Path $PSScriptRoot 'jarvis.vbs')
[IO.File]::WriteAllText((Join-Path $dest 'jarvis.vbs'), $vbs, [Text.Encoding]::Unicode)
Copy-Item (Join-Path $PSScriptRoot '..\..\jarvis\web\static\favicon.ico') (Join-Path $dest 'jarvis.ico') -Force

$ws = New-Object -ComObject WScript.Shell
function New-JarvisLink([string]$path, [string]$extra, [string]$desc) {
    $l = $ws.CreateShortcut($path)
    $l.TargetPath = Join-Path $env:WINDIR 'System32\wscript.exe'
    $l.Arguments = ('"{0}" {1}' -f (Join-Path $dest 'jarvis.vbs'), $extra).Trim()
    $l.WorkingDirectory = $dest
    $l.IconLocation = Join-Path $dest 'jarvis.ico'
    $l.Description = $desc
    $l.Save()
    "created $path"
}
# ASCII only below: Windows PowerShell 5.1 reads a BOM-less script as ANSI
New-JarvisLink $appLink '' 'Open Jarvis, the study planner agent'
New-JarvisLink $srvLink '/background' 'Start the Jarvis server at login'
"done. Double-click the Jarvis icon on the desktop."
