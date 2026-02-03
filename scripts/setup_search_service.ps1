param(
    [Parameter()]
    [ValidateSet("native", "twostage")]
    [string]$Mode = "twostage",
    
    [Parameter()]
    [switch]$SkipUpload
)

$venvPythonPath = "./.venv/scripts/python.exe"
if (Test-Path -Path "/usr") {
  # fallback to Linux venv path
  $venvPythonPath = "./.venv/bin/python"
}

# Only create venv and install dependencies if venv doesn't exist
if (-not (Test-Path -Path $venvPythonPath)) {
  $pythonCmd = Get-Command python -ErrorAction SilentlyContinue
  if (-not $pythonCmd) {
    # fallback to python3 if python not found
    $pythonCmd = Get-Command python3 -ErrorAction SilentlyContinue
  }

  Write-Host 'Creating python virtual environment ".venv"'
  Start-Process -FilePath ($pythonCmd).Source -ArgumentList "-m venv ./.venv" -Wait -NoNewWindow

  Write-Host 'Installing dependencies from "requirements.txt" into virtual environment'
  Start-Process -FilePath $venvPythonPath -ArgumentList "-m pip install -r app/backend/requirements.txt" -Wait -NoNewWindow
} else {
  Write-Host 'Using existing virtual environment ".venv"'
}

# Build arguments for Python script
$pythonArgs = "app/backend/setup_search_service.py --mode $Mode"
if ($SkipUpload) {
    $pythonArgs += " --skip-upload"
}

Write-Host "Setting up search service (mode: $Mode)..."
Start-Process -FilePath $venvPythonPath -ArgumentList $pythonArgs -Wait -NoNewWindow
