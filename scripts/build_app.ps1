<#
.SYNOPSIS
    Build the standalone Windows desktop App bundle (dist\ExiliumPilot\ExiliumPilot.exe).
.DESCRIPTION
    1. Builds the React/TypeScript WebUI bundle (web\dist\).
    2. Packages ExiliumPilot using PyInstaller (--onedir --windowed) with Edge WebView2,
       OpenCV, RapidOCR ONNX models, FastAPI, and Uvicorn hidden imports.
    3. Copies editable assets\ and docs directly alongside ExiliumPilot.exe so users can
       capture and save Vision Studio templates without touching internal files.
#>
param(
    [switch]$SkipWebBuild
)

$ErrorActionPreference = "Stop"
$RepoRoot = Resolve-Path (Join-Path $PSScriptRoot "..")
Set-Location $RepoRoot

if (-not $SkipWebBuild) {
    Write-Host "[1/3] Building WebUI production bundle..." -ForegroundColor Cyan
    Push-Location (Join-Path $RepoRoot "web")
    try {
        npm run typecheck
        if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
        npm run build
        if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
    } finally {
        Pop-Location
    }
}

$WebDistIndex = Join-Path $RepoRoot "web\dist\index.html"
if (-not (Test-Path $WebDistIndex)) {
    Write-Error "Missing web\dist\index.html. Run without -SkipWebBuild or build web\ first."
    exit 1
}

$WebDistDir = Join-Path $RepoRoot "web\dist"
$DemoScenario = Join-Path $RepoRoot "tests\fixtures\demo_scenario.yaml"

Write-Host "[2/3] Packaging standalone ExiliumPilot.exe via PyInstaller (--onedir --windowed)..." -ForegroundColor Cyan
uv run pyinstaller `
    --noconfirm `
    --clean `
    --onedir `
    --windowed `
    --name "ExiliumPilot" `
    --specpath "build" `
    --distpath "dist" `
    --workpath "build\pyinstaller" `
    --add-data "$WebDistDir;web\dist" `
    --add-data "$DemoScenario;." `
    --collect-data "rapidocr_onnxruntime" `
    --collect-binaries "onnxruntime" `
    --collect-submodules "onnxruntime" `
    --collect-all "webview" `
    --collect-all "clr_loader" `
    --collect-all "pythonnet" `
    --hidden-import "uvicorn.logging" `
    --hidden-import "uvicorn.loops" `
    --hidden-import "uvicorn.loops.auto" `
    --hidden-import "uvicorn.protocols" `
    --hidden-import "uvicorn.protocols.http" `
    --hidden-import "uvicorn.protocols.http.auto" `
    --hidden-import "uvicorn.protocols.websockets" `
    --hidden-import "uvicorn.protocols.websockets.auto" `
    --hidden-import "uvicorn.lifespan" `
    --hidden-import "uvicorn.lifespan.on" `
    "src\exilium_pilot\desktop.py"

if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }

Write-Host "[3/3] Staging user-editable assets/ and documentation beside ExiliumPilot.exe..." -ForegroundColor Cyan
$OutDir = Join-Path $RepoRoot "dist\ExiliumPilot"
$OutAssets = Join-Path $OutDir "assets"
if (Test-Path $OutAssets) {
    Remove-Item -Recurse -Force $OutAssets
}
Copy-Item -Recurse -Force (Join-Path $RepoRoot "assets") $OutAssets
Copy-Item -Force (Join-Path $RepoRoot "README.md") (Join-Path $OutDir "README.md")
Copy-Item -Force (Join-Path $RepoRoot "DISCLAIMER.md") (Join-Path $OutDir "DISCLAIMER.md")

Write-Host ""
Write-Host "Build complete! Double-click to launch:" -ForegroundColor Green
Write-Host "  $OutDir\ExiliumPilot.exe" -ForegroundColor Yellow
