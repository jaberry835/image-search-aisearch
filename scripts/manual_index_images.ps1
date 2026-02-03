param(
    [Parameter()]
    [string]$IndexSuffix = "-twostage",
    
    [Parameter()]
    [int]$MaxImages = 0,
    
    [Parameter()]
    [int]$Workers = 4
)

$venvPythonPath = "./.venv/scripts/python.exe"
if (Test-Path -Path "/usr") {
  $venvPythonPath = "./.venv/bin/python"
}

# Only create venv and install dependencies if venv doesn't exist
if (-not (Test-Path -Path $venvPythonPath)) {
  $pythonCmd = Get-Command python -ErrorAction SilentlyContinue
  if (-not $pythonCmd) {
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
$pythonArgs = "app/backend/manual_index_images.py --index-suffix $IndexSuffix --workers $Workers"
if ($MaxImages -gt 0) {
    $pythonArgs += " --max-images $MaxImages"
}

Write-Host "Running manual image indexing pipeline..."
Start-Process -FilePath $venvPythonPath -ArgumentList $pythonArgs -Wait -NoNewWindow
