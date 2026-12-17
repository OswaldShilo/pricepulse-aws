<#
  PricePulse data pipeline, native Windows (PowerShell). Same targets as the Makefile:
    .\make.ps1 setup | silver | silver-table -T orders | gold | gold-table -T fact_sales | test | lint | build-glue | build-lambda | clean-silver
  Native Spark on Windows needs JAVA_HOME (JDK 17) and HADOOP_HOME with winutils.exe + hadoop.dll; see README.
  Uses .venv-win so it never clashes with the WSL/Linux .venv in the same folder.
#>
param(
    [Parameter(Position = 0)]
    [ValidateSet("help", "setup", "silver", "silver-table", "gold", "gold-table", "test", "lint", "build-glue", "build-lambda", "clean-silver")]
    [string]$Target = "help",
    [string]$T = ""
)

$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot
$Venv = ".venv-win"
$Py = Join-Path $Venv "Scripts\python.exe"

function Invoke-Checked([string]$Exe, [string[]]$ArgList) {
    & $Exe @ArgList
    if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
}

switch ($Target) {
    "help" {
        Write-Output "  .\make.ps1 setup                 create $Venv (Python 3.11) and install deps + dev tools"
        Write-Output "  .\make.ps1 silver                Bronze -> Silver for every table, checks, report"
        Write-Output "  .\make.ps1 silver-table -T x     one table (e.g. -T orders)"
        Write-Output "  .\make.ps1 gold                  Silver -> Gold for every table, checks, report"
        Write-Output "  .\make.ps1 gold-table -T x       one Gold table (e.g. -T fact_sales)"
        Write-Output "  .\make.ps1 test                  pytest on tests/fixtures"
        Write-Output "  .\make.ps1 lint                  ruff check"
        Write-Output "  .\make.ps1 build-glue            dist\pipeline.zip + Glue job scripts, self-tested"
        Write-Output "  .\make.ps1 build-lambda          dist\analytics_lambda.zip (analytics API), self-tested"
        Write-Output "  .\make.ps1 clean-silver          empty datas\silver (keeps .gitkeep)"
    }
    "setup" {
        if (Get-Command uv -ErrorAction SilentlyContinue) {
            Invoke-Checked "uv" @("venv", "--python", "3.11", $Venv)
            Invoke-Checked "uv" @("pip", "install", "--python", $Py, "-e", ".[dev]")
        }
        elseif (Get-Command py -ErrorAction SilentlyContinue) {
            Invoke-Checked "py" @("-3.11", "-m", "venv", $Venv)
            Invoke-Checked $Py @("-m", "pip", "install", "-U", "pip")
            Invoke-Checked $Py @("-m", "pip", "install", "-e", ".[dev]")
        }
        else { throw "Need Python 3.11: install uv (recommended) or the py launcher with 3.11." }
        if (-not (Test-Path ".env")) { Copy-Item ".env.example" ".env" }
        Invoke-Checked $Py @("-c", "import pyspark, sys; print('ready: Python', sys.version.split()[0], '/ PySpark', pyspark.__version__)")
    }
    "silver" { Invoke-Checked $Py @("-m", "pipeline.silver.run", "--all") }
    "silver-table" {
        if (-not $T) { Write-Output "usage: .\make.ps1 silver-table -T <table>"; exit 2 }
        Invoke-Checked $Py @("-m", "pipeline.silver.run", "--table", $T)
    }
    "gold" { Invoke-Checked $Py @("-m", "pipeline.gold.run", "--all") }
    "gold-table" {
        if (-not $T) { Write-Output "usage: .\make.ps1 gold-table -T <table>"; exit 2 }
        Invoke-Checked $Py @("-m", "pipeline.gold.run", "--table", $T)
    }
    "test" { Invoke-Checked $Py @("-m", "pytest") }
    "lint" { Invoke-Checked (Join-Path $Venv "Scripts\ruff.exe") @("check", ".") }
    "build-glue" { Invoke-Checked $Py @("scripts\build_glue_zip.py") }
    "build-lambda" { Invoke-Checked $Py @("scripts\build_lambda_zip.py") }
    "clean-silver" {
        Get-ChildItem "datas\silver" -Force | Where-Object Name -ne ".gitkeep" | Remove-Item -Recurse -Force
    }
}
