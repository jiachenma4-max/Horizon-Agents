# 把要發佈的檔案打包成 installer\payload.zip：
# - 版本庫追蹤的檔案 + 還沒提交但沒被 .gitignore 排除的檔案（git ls-files）；
# - 編譯出的 Horizon.exe、launcher\HorizonSensors.exe（.gitignore 排除了 *.exe，這裏單獨加）；
# - 不包含 installer\ 自己、測試資料，以及 config.json、data\、runtime\ 這些私人或下載來的東西（.gitignore 已排除）。
$ErrorActionPreference = "Stop"
$root = (Resolve-Path "$PSScriptRoot\..").Path
[Console]::OutputEncoding = [Text.Encoding]::UTF8
$files = git -C $root -c core.quotepath=false ls-files --cached --others --exclude-standard
if ($LASTEXITCODE -ne 0) { throw "git ls-files failed" }
$files = $files | Where-Object { $_ -and -not $_.StartsWith("installer/") -and (Test-Path -LiteralPath (Join-Path $root $_)) }
$files += @("Horizon.exe", "launcher/HorizonSensors.exe") | Where-Object { Test-Path -LiteralPath (Join-Path $root $_) }
if (-not ($files -contains "Horizon.exe")) { throw "Horizon.exe not built" }
Add-Type -AssemblyName System.IO.Compression
Add-Type -AssemblyName System.IO.Compression.FileSystem
$zipPath = Join-Path $PSScriptRoot "payload.zip"
if (Test-Path $zipPath) { Remove-Item $zipPath }
$zip = [System.IO.Compression.ZipFile]::Open($zipPath, "Create")
try {
  foreach ($f in $files) {
    [System.IO.Compression.ZipFileExtensions]::CreateEntryFromFile($zip, (Join-Path $root $f), $f.Replace("\", "/"), "Optimal") | Out-Null
  }
} finally { $zip.Dispose() }
"payload.zip: {0} files, {1:N1} MB" -f $files.Count, ((Get-Item $zipPath).Length / 1MB)
