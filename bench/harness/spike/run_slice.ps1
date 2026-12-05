# run_slice.ps1 - the Windows-arm slice from one command.
#
#   powershell -ExecutionPolicy Bypass -File bench\harness\spike\run_slice.ps1 [-Out DIR] [-SummaryDir DIR] [-Stages build,dump,...]
#
# Makes the spike's own venv on first use (needs a Python 3 interpreter: -Python, else `py`, else
# `python` on PATH), installs requirements.txt into it, and runs run_slice.py.  Installs nothing
# outside this folder's .venv and changes nothing on the machine.
param(
    [string]$Out = "",
    [string]$SummaryDir = "",
    [string[]]$Stages = @(),
    [string]$Python = ""
)
$ErrorActionPreference = "Stop"
$here = Split-Path -Parent $MyInvocation.MyCommand.Path
$venvPy = Join-Path $here ".venv\Scripts\python.exe"
if (-not (Test-Path $venvPy)) {
    if (-not $Python) {
        $known = Join-Path $env:LOCALAPPDATA "Python\pythoncore-3.14-64\python.exe"
        if (Test-Path $known) { $Python = $known }
        elseif (Get-Command py -ErrorAction SilentlyContinue) { $Python = "py" }
        else { $Python = "python" }
    }
    Write-Host "creating venv with $Python"
    & $Python -m venv (Join-Path $here ".venv")
    if ($LASTEXITCODE -ne 0) { throw "could not create the venv" }
}
& $venvPy -m pip install --quiet --disable-pip-version-check -r (Join-Path $here "requirements.txt")
if ($LASTEXITCODE -ne 0) { throw "pip install failed" }
$env:PYTHONDONTWRITEBYTECODE = "1"
$env:PYTHONUTF8 = "1"
$repo = (Resolve-Path (Join-Path $here "..\..\..")).Path
$env:PYTHONPATH = @($repo, "$repo\oracles", "$repo\toolbox\FuncMatch_msvc", "$repo\bench\FuncJudge_msvc") -join ";"
$cmd = @((Join-Path $here "run_slice.py"))
if ($Out) { $cmd += @("--out", $Out) }
if ($SummaryDir) { $cmd += @("--summary-dir", $SummaryDir) }
if ($Stages.Count) { $cmd += @("--stages") + $Stages }
& $venvPy @cmd
exit $LASTEXITCODE
