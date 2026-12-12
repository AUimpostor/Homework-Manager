param([Parameter(Mandatory = $true)][string] $ExampleFile)
$ErrorActionPreference = 'Stop'
Get-Content -LiteralPath $ExampleFile -Encoding UTF8
Write-Output 'PowerShell example completed'
