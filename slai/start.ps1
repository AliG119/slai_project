param([Parameter(ValueFromRemainingArguments=$true)][string[]]$AppArgs)
$ErrorActionPreference = 'Stop'
Set-Location -LiteralPath $PSScriptRoot
$slaiPython = $env:SLAI_PYTHON
if (-not $slaiPython) {
    if (Test-Path -LiteralPath 'D:\conda_envs\slai\python.exe') {
        $slaiPython = 'D:\conda_envs\slai\python.exe'
    } else {
        $slaiPython = 'python'
    }
}
& $slaiPython (Join-Path $PSScriptRoot 'run.py') @AppArgs
exit $LASTEXITCODE
