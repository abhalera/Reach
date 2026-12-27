param([switch]$InstallerOnly, [switch]$AppOnly,
      [string]$Compiler = "$PSScriptRoot\.build-cache\nsis\Bin\makensis.exe")
$ErrorActionPreference = "Stop"
Set-Location -LiteralPath $PSScriptRoot
$python = ".\.venv\Scripts\python.exe"
if (!(Test-Path .\hand_landmarker.task)) {
    & "$PSScriptRoot\download_model.ps1"
}
if (!$InstallerOnly) {
    & $python make_icon.py
    if ($LASTEXITCODE) { throw "Icon build failed" }
    & $python -m PyInstaller --noconfirm --log-level WARN Reach.spec
    if ($LASTEXITCODE) { throw "Application build failed" }
}
if (!$AppOnly) {
    $root = (Resolve-Path .\dist\Reach).Path
    $items = Get-ChildItem -LiteralPath "$root\_internal" -Recurse -Force
    $inventory = foreach ($item in $items | Sort-Object FullName -Descending) {
        $relative = $item.FullName.Substring($root.Length).Replace('$','$$')
        $verb = if ($item.PSIsContainer) { "RMDir" } else { "Delete" }
        $verb + ' "$INSTDIR' + $relative + '"'
    }
    $inventory += 'RMDir "$INSTDIR\_internal"'
    Set-Content -LiteralPath .\build\inventory.nsh -Value $inventory -Encoding UTF8
    & $Compiler /V2 installer.nsi
    if ($LASTEXITCODE) { throw "Installer build failed" }
}
