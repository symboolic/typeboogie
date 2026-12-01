# Run from a native x64 PowerShell, with uv installed.
. "$PSScriptRoot/windows_helpers.ps1"
Assert-WindowsX64
$KeyPianoRoot = Split-Path $PSScriptRoot -Parent
$KeyPianoAssets = if ($env:KEYPIANO_ASSETS) { $env:KEYPIANO_ASSETS } else { Join-Path $KeyPianoRoot 'build/assets' }
$KeyPianoAssets = $ExecutionContext.SessionState.Path.GetUnresolvedProviderPathFromPSPath($KeyPianoAssets)
$ProgressPreference = 'SilentlyContinue'

Push-Location $KeyPianoRoot
try {
    Invoke-Checked 'uv' @('sync', '--frozen', '--python', '3.12')
    Invoke-Checked 'uv' @('run', '--frozen', 'python', 'scripts/fetch_assets.py')
    Invoke-Checked 'uv' @('run', '--frozen', 'python', '-c', 'import struct; assert struct.calcsize(chr(80)) == 8')
    $KeyPianoSoundFont = Join-Path $KeyPianoRoot 'assets/audio/GeneralUser-GS.sf2'
    $stream = [IO.File]::OpenRead($KeyPianoSoundFont)
    try {
        $magic = New-Object byte[] 4
        if ($stream.Read($magic, 0, 4) -ne 4 -or [Text.Encoding]::ASCII.GetString($magic) -ne 'RIFF') {
            throw 'SoundFont invalid; run scripts/fetch_assets.py.'
        }
    } finally { $stream.Dispose() }

    $KeyPianoVersion = '2.6.2'
    $KeyPianoArchiveName = "fluidsynth-v$KeyPianoVersion-win10-x64-cpp11"
    $FluidSynthSha256 = '808295345d43c9c428f3fa87d29fbf97a9926f356df95559ff2689f3bd4072d7'
    New-Item -ItemType Directory -Force $KeyPianoAssets | Out-Null
    $work = Join-Path $KeyPianoAssets ('download-' + [Guid]::NewGuid().ToString('N'))
    New-Item -ItemType Directory $work | Out-Null
    try {
        # Download and verify every time: a stale/partial local install cannot pass setup.
        [Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
        $archive = Join-Path $work 'fluidsynth.zip'
        Invoke-WebRequest -UseBasicParsing -Uri "https://github.com/FluidSynth/fluidsynth/releases/download/v$KeyPianoVersion/$KeyPianoArchiveName.zip" -OutFile $archive
        if ((Get-FileHash -Algorithm SHA256 $archive).Hash.ToLowerInvariant() -ne $FluidSynthSha256) {
            throw 'FluidSynth archive SHA-256 mismatch.'
        }
        Expand-Archive -Path $archive -DestinationPath $work
        $destination = Join-Path $KeyPianoAssets 'fluidsynth'
        if (Test-Path $destination) { Remove-Item -Recurse -Force $destination }
        Move-Item (Join-Path $work $KeyPianoArchiveName) $destination
    } finally { Remove-Item -Recurse -Force $work }
    Write-Host "Windows assets ready in $KeyPianoAssets"
} finally { Pop-Location }
