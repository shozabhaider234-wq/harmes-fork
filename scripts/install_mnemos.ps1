param(
    [Parameter(Mandatory=$true)][string]$Archive,
    [Parameter(Mandatory=$true)][ValidatePattern('^[a-fA-F0-9]{64}$')][string]$Sha256,
    [string]$Prefix = (Join-Path $env:LOCALAPPDATA 'MnemosApp'),
    [switch]$AddToUserPath = $true
)
$ErrorActionPreference = 'Stop'
$bootstrap = Join-Path $PSScriptRoot 'install_mnemos.py'
if (!(Test-Path -LiteralPath $bootstrap -PathType Leaf)) {
    throw 'Download install_mnemos.py from the same Mnemos release into this directory.'
}
& python $bootstrap --archive $Archive --sha256 $Sha256 --prefix $Prefix
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
$bin = [IO.Path]::GetFullPath((Join-Path $Prefix 'bin'))
if ($bin -notin ($env:PATH -split ';')) { $env:PATH = "$bin;$env:PATH" }
if ($AddToUserPath) {
    $previous = [Environment]::GetEnvironmentVariable('Path', 'User')
    if ($bin -notin ($previous -split ';')) {
        $entries = @($bin) + @($previous -split ';' | Where-Object { $_ })
        [Environment]::SetEnvironmentVariable('Path', ($entries -join ';'), 'User')
    }
    if ($bin -notin ([Environment]::GetEnvironmentVariable('Path', 'User') -split ';')) {
        throw "Could not persist the Mnemos launcher directory to your user PATH: $bin"
    }
    Write-Host 'The Mnemos launcher directory was added to your user PATH. Reopen other terminals to pick it up.'
}
Write-Host 'Launch with mnemos.'
