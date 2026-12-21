Set-Location $PSScriptRoot
if (-not (Test-Path ".venv")) {
    py -3.11 -m venv .venv
    if ($LASTEXITCODE -ne 0) { py -3 -m venv .venv }
}
& .\.venv\Scripts\Activate.ps1
if (-not (Test-Path ".env")) {
    Copy-Item ".env.example" ".env"
    Write-Host "[JP-DTT] Created .env from .env.example."
}
python -m pip install --upgrade pip
python -m pip install -r requirements.txt
python run.py @args
