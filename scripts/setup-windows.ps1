# ============================================================================
# Persona Stream — Windows Setup Script
# ============================================================================
# Run in PowerShell as Administrator:
#   Set-ExecutionPolicy Bypass -Scope Process -Force
#   .\scripts\setup-windows.ps1
# ============================================================================

$ErrorActionPreference = "Stop"
$ProjectRoot = Split-Path -Parent (Split-Path -Parent $PSCommandPath)
$ThirdParty = Join-Path $ProjectRoot "third-party"
$Models = Join-Path $ProjectRoot "models"
$Venv = Join-Path $ProjectRoot ".venv"

Write-Host "============================================" -ForegroundColor Cyan
Write-Host "  Persona Stream — Windows Setup" -ForegroundColor Cyan
Write-Host "============================================" -ForegroundColor Cyan
Write-Host ""

# ---------------------------------------------------------------------------
# 1. Check prerequisites
# ---------------------------------------------------------------------------
Write-Host "[1/7] Checking prerequisites..." -ForegroundColor Yellow

# Check Python
if (-not (Get-Command python -ErrorAction SilentlyContinue)) {
    Write-Host "  ERROR: Python 3.10+ required. Install from https://python.org" -ForegroundColor Red
    exit 1
}

# Check Git
if (-not (Get-Command git -ErrorAction SilentlyContinue)) {
    Write-Host "  ERROR: Git required. Install from https://git-scm.com" -ForegroundColor Red
    exit 1
}

# Check NVIDIA GPU
$gpu = Get-WmiObject Win32_VideoController | Where-Object { $_.Name -like "*NVIDIA*" }
if (-not $gpu) {
    Write-Host "  WARNING: No NVIDIA GPU detected. Performance will be severely limited." -ForegroundColor Red
}
else {
    Write-Host "  GPU: $($gpu.Name)" -ForegroundColor Green
}

Write-Host "  ✓ Prerequisites OK" -ForegroundColor Green

# ---------------------------------------------------------------------------
# 2. Install Chocolatey packages
# ---------------------------------------------------------------------------
Write-Host "[2/7] Installing system dependencies via winget/choco..." -ForegroundColor Yellow

# Install OBS Studio
if (-not (Test-Path "C:\Program Files\obs-studio")) {
    Write-Host "  Installing OBS Studio..."
    winget install -e --id OBSProject.OBSStudio --accept-package-agreements --accept-source-agreements 2>$null
}

# Install FFmpeg
if (-not (Get-Command ffmpeg -ErrorAction SilentlyContinue)) {
    Write-Host "  Installing FFmpeg..."
    winget install -e --id Gyan.FFmpeg --accept-package-agreements --accept-source-agreements 2>$null
}

Write-Host "  ✓ System dependencies installed" -ForegroundColor Green

# ---------------------------------------------------------------------------
# 3. Virtual Camera (OBS Virtual Camera is built-in on Windows)
# ---------------------------------------------------------------------------
Write-Host "[3/7] Virtual camera setup..." -ForegroundColor Yellow
Write-Host "  OBS Virtual Camera is built into OBS 26+. No extra install needed." -ForegroundColor Green
Write-Host "  For standalone virtual cam: install VB-Audio VoiceMeeter (includes virtual cam)" -ForegroundColor Gray
Write-Host "  ✓ Virtual camera ready (via OBS)" -ForegroundColor Green

# ---------------------------------------------------------------------------
# 4. Virtual Audio (VB-CABLE)
# ---------------------------------------------------------------------------
Write-Host "[4/7] Setting up virtual audio..." -ForegroundColor Yellow
Write-Host "  Download VB-CABLE from: https://vb-audio.com/Cable/" -ForegroundColor Gray
Write-Host "  This creates a virtual audio device for routing transformed voice." -ForegroundColor Gray
Write-Host "  ⚠ Manual install required — run VB-CABLE installer as admin" -ForegroundColor Yellow

# ---------------------------------------------------------------------------
# 5. Python environment
# ---------------------------------------------------------------------------
Write-Host "[5/7] Creating Python virtual environment..." -ForegroundColor Yellow
python -m venv $Venv
& "$Venv\Scripts\Activate.ps1"
pip install --upgrade pip wheel setuptools -q
pip install -r "$ProjectRoot\requirements.txt" -q
Write-Host "  ✓ Python environment at $Venv" -ForegroundColor Green

# ---------------------------------------------------------------------------
# 6. Deep-Live-Cam
# ---------------------------------------------------------------------------
Write-Host "[6/7] Installing Deep-Live-Cam..." -ForegroundColor Yellow
New-Item -ItemType Directory -Path $ThirdParty -Force | Out-Null

if (-not (Test-Path "$ThirdParty\Deep-Live-Cam")) {
    git clone https://github.com/hacksider/Deep-Live-Cam.git "$ThirdParty\Deep-Live-Cam"
}

Push-Location "$ThirdParty\Deep-Live-Cam"
pip install -r requirements.txt -q 2>$null
Pop-Location

# Models
New-Item -ItemType Directory -Path "$Models\face-swap" -Force | Out-Null
Write-Host "  ✓ Deep-Live-Cam installed" -ForegroundColor Green
Write-Host "  Download models manually:" -ForegroundColor Gray
Write-Host "    inswapper_128.onnx -> models\face-swap\" -ForegroundColor Gray
Write-Host "    GFPGANv1.4.onnx   -> models\face-swap\" -ForegroundColor Gray

# ---------------------------------------------------------------------------
# 7. RVC Voice
# ---------------------------------------------------------------------------
Write-Host "[7/7] Installing RVC..." -ForegroundColor Yellow
if (-not (Test-Path "$ThirdParty\RVC")) {
    git clone https://github.com/RVC-Project/Retrieval-based-Voice-Conversion-WebUI.git "$ThirdParty\RVC"
}
Push-Location "$ThirdParty\RVC"
pip install -r requirements.txt -q 2>$null
Pop-Location

New-Item -ItemType Directory -Path "$Models\voice" -Force | Out-Null
Write-Host "  ✓ RVC installed" -ForegroundColor Green

# ---------------------------------------------------------------------------
# Create directories
# ---------------------------------------------------------------------------
New-Item -ItemType Directory -Path "$ProjectRoot\personas\active" -Force | Out-Null
New-Item -ItemType Directory -Path "$ProjectRoot\personas\presets" -Force | Out-Null
New-Item -ItemType Directory -Path "$ProjectRoot\logs" -Force | Out-Null
New-Item -ItemType Directory -Path "$ProjectRoot\recordings" -Force | Out-Null

Write-Host ""
Write-Host "============================================" -ForegroundColor Cyan
Write-Host "  ✓ Setup Complete!" -ForegroundColor Green
Write-Host "============================================" -ForegroundColor Cyan
Write-Host ""
Write-Host "Remaining manual steps:" -ForegroundColor Yellow
Write-Host "  1. Install VB-CABLE: https://vb-audio.com/Cable/" -ForegroundColor White
Write-Host "  2. Install CUDA Toolkit: https://developer.nvidia.com/cuda-downloads" -ForegroundColor White
Write-Host "  3. Place persona face:  personas\active\face.jpg" -ForegroundColor White
Write-Host "  4. Add stream keys:     copy config\stream-keys.example.env config\stream-keys.env" -ForegroundColor White
Write-Host "  5. Launch:              python launch.py" -ForegroundColor White
Write-Host ""
