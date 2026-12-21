$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $PSScriptRoot
$Py = Join-Path $Root ".venv\Scripts\python.exe"

Write-Host "==> Đang đóng gói HVSub bằng PyInstaller..." -ForegroundColor Cyan
& $Py -m PyInstaller --noconfirm --clean (Join-Path $PSScriptRoot "hvsub.spec") --distpath (Join-Path $Root "dist") --workpath (Join-Path $Root "build")
if ($LASTEXITCODE -ne 0) {
    throw "PyInstaller build thất bại (mã lỗi $LASTEXITCODE). Hãy đảm bảo đã đóng cửa sổ HVSub.exe trước khi build lại."
}

$ExePath = Join-Path $Root "dist\HVSub\HVSub.exe"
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
    & $Iscc (Join-Path $PSScriptRoot "hvsub.iss")
    Write-Host "==> Hoàn tất bộ cài tại: $Root\dist\installer" -ForegroundColor Green
} else {
    Write-Host "==> Chưa cài Inno Setup 6 (ISCC.exe). Đã tạo bản portable tại: $Root\dist\HVSub" -ForegroundColor Yellow
}
