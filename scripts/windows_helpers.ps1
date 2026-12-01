Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'

function Invoke-Checked {
    param([string]$Program, [string[]]$Arguments)
    $command = Get-Command $Program -ErrorAction Stop
    # Windows PowerShell 5.1 may wrap redirected native stderr as ErrorRecords.
    # Native command success is determined by its exit code, not by stderr output.
    $ErrorActionPreference = 'Continue'
    & $command @Arguments
    if ($LASTEXITCODE -ne 0) {
        throw "$Program failed with exit code $LASTEXITCODE"
    }
}

function Assert-WindowsX64 {
    if ([Environment]::OSVersion.Platform -ne [PlatformID]::Win32NT -or
        -not [Environment]::Is64BitProcess -or $env:PROCESSOR_ARCHITECTURE -ne 'AMD64') {
        throw 'Use 64-bit PowerShell on Windows 10/11 x64.'
    }
}
