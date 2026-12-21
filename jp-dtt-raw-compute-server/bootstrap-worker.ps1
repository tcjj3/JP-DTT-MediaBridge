param(
    [Parameter(ValueFromRemainingArguments = $true)]
    [string[]]$WorkerArgs
)

$ErrorActionPreference = "Stop"
Set-Location -LiteralPath $PSScriptRoot

function Write-Step([string]$Message) {
    Write-Host "[JP-DTT] $Message" -ForegroundColor Cyan
}

function Test-Python([string]$Executable) {
    try {
        & $Executable -c "import platform,struct,sys; ok=(sys.implementation.name=='cpython' and sys.version_info[:2] in ((3,11),(3,12)) and struct.calcsize('P')*8==64); print(f'{sys.version.split()[0]} | {platform.architecture()[0]} | {sys.executable}'); raise SystemExit(0 if ok else 9)"
        return ($LASTEXITCODE -eq 0)
    }
    catch {
        return $false
    }
}

function Find-SupportedPython {
    $launcher = Get-Command py -ErrorAction SilentlyContinue
    if ($launcher) {
        foreach ($version in @("3.12", "3.11")) {
            try {
                $candidate = (& py "-$version" -c "import sys; print(sys.executable)" 2>$null | Select-Object -Last 1).Trim()
                if ($candidate -and (Test-Path -LiteralPath $candidate) -and (Test-Python $candidate)) {
                    return $candidate
                }
            }
            catch {}
        }
    }

    $python = Get-Command python -ErrorAction SilentlyContinue
    if ($python -and (Test-Python $python.Source)) {
        return $python.Source
    }

    return $null
}

Write-Step "Checking Python runtime..."
$basePython = Find-SupportedPython
if (-not $basePython) {
    Write-Host ""
    Write-Host "A supported 64-bit CPython was not found." -ForegroundColor Red
    Write-Host "Install Python 3.12 x64, then run start-worker.bat again:" -ForegroundColor Yellow
    Write-Host "  winget install -e --id Python.Python.3.12" -ForegroundColor White
    Write-Host ""
    Write-Host "The generic 'py -3' command is intentionally not used because it may select" -ForegroundColor DarkGray
    Write-Host "Python 3.13/3.14/free-threaded builds that do not have compatible wheels." -ForegroundColor DarkGray
    exit 2
}

Write-Step "Using: $basePython"
$venvPython = Join-Path $PSScriptRoot ".venv\Scripts\python.exe"
$rebuild = $false

if (Test-Path -LiteralPath $venvPython) {
    Write-Step "Checking existing virtual environment..."
    if (-not (Test-Python $venvPython)) {
        Write-Host "[JP-DTT] Existing .venv uses an unsupported Python and will be rebuilt." -ForegroundColor Yellow
        $rebuild = $true
    }
}
else {
    $rebuild = $true
}

if ($rebuild -and (Test-Path -LiteralPath (Join-Path $PSScriptRoot ".venv"))) {
    Remove-Item -LiteralPath (Join-Path $PSScriptRoot ".venv") -Recurse -Force
}

if (-not (Test-Path -LiteralPath $venvPython)) {
    Write-Step "Creating a clean virtual environment..."
    & $basePython -m venv .venv
    if ($LASTEXITCODE -ne 0) { throw "venv creation failed" }
}

# Prevent compiler/toolchain variables from forcing source builds.
foreach ($name in @(
    "CC", "CXX", "CMAKE_ARGS", "CMAKE_GENERATOR", "MESON",
    "NINJA", "DISTUTILS_USE_SDK", "MSSdk"
)) {
    Remove-Item "Env:$name" -ErrorAction SilentlyContinue
}
$env:PIP_ONLY_BINARY = ":all:"
$env:PIP_PREFER_BINARY = "1"
$env:PIP_DISABLE_PIP_VERSION_CHECK = "1"
$env:PYTHONNOUSERSITE = "1"

$stamp = Join-Path $PSScriptRoot ".venv\.jp-dtt-worker-deps-v3"
if (-not (Test-Path -LiteralPath $stamp)) {
    Write-Step "Installing binary-only dependencies..."
    & $venvPython -m pip install --upgrade "pip>=24,<27" setuptools wheel
    if ($LASTEXITCODE -ne 0) { throw "pip bootstrap failed" }

    & $venvPython -m pip install --only-binary=:all: --requirement requirements-worker.txt
    if ($LASTEXITCODE -ne 0) {
        Write-Host ""
        Write-Host "Binary wheel installation failed. No source compilation was attempted." -ForegroundColor Red
        Write-Host "Run diagnose-python.bat and send its output." -ForegroundColor Yellow
        exit 3
    }

    & $venvPython -c "import faster_whisper,numpy,dotenv; print('Dependency check OK | NumPy', numpy.__version__, '| faster-whisper', faster_whisper.__version__)"
    if ($LASTEXITCODE -ne 0) { throw "dependency import check failed" }

    New-Item -ItemType File -Path $stamp -Force | Out-Null
}
else {
    Write-Step "Dependencies already installed."
}

if (-not (Test-Path -LiteralPath ".env")) {
    Copy-Item -LiteralPath ".env.example" -Destination ".env"
    Write-Host "[JP-DTT] Created .env from .env.example. Check llama.cpp paths when translation is enabled." -ForegroundColor Yellow
}

Write-Step "Starting GPU Worker..."
& $venvPython worker.py @WorkerArgs
exit $LASTEXITCODE
