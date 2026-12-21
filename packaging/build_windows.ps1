$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $PSScriptRoot
$Py = Join-Path $Root ".venv\Scripts\python.exe"

Write-Host "==> Đang đóng gói Hikari Studio bằng PyInstaller..." -ForegroundColor Cyan
& $Py -m PyInstaller --noconfirm --clean (Join-Path $PSScriptRoot "hikari_studio.spec") --distpath (Join-Path $Root "dist") --workpath (Join-Path $Root "build")

$ExePath = Join-Path $Root "dist\HikariStudio\HikariStudio.exe"
if (-not (Test-Path $ExePath)) {
    throw "Không tìm thấy file thực thi sau khi build: $ExePath"
}
Write-Host "==> Build thành công: $ExePath" -ForegroundColor Green

$Iscc = Get-Command ISCC.exe -ErrorAction SilentlyContinue
if (-not $Iscc) {
    $DefaultIscc = "C:\Program Files (x86)\Inno Setup 6\ISCC.exe"
    if (Test-Path $DefaultIscc) { $Iscc = $DefaultIscc }
}
if ($Iscc) {
    Write-Host "==> Đang tạo bộ cài đặt Windows (Inno Setup)..." -ForegroundColor Cyan
    & $Iscc (Join-Path $PSScriptRoot "hikari_studio.iss")
    Write-Host "==> Hoàn tất bộ cài tại: $Root\dist\installer" -ForegroundColor Green
} else {
    Write-Host "==> Chưa cài Inno Setup 6 (ISCC.exe). Đã tạo bản portable tại: $Root\dist\HikariStudio" -ForegroundColor Yellow
}
