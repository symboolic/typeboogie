# Local build only: does not commit, tag, sign, upload or publish a release.
. "$PSScriptRoot/windows_helpers.ps1"
Assert-WindowsX64
$KeyPianoRoot = Split-Path $PSScriptRoot -Parent
$KeyPianoAssets = if ($env:KEYPIANO_ASSETS) { $env:KEYPIANO_ASSETS } else { Join-Path $KeyPianoRoot 'build/assets' }
$KeyPianoAssets = $ExecutionContext.SessionState.Path.GetUnresolvedProviderPathFromPSPath($KeyPianoAssets)

Push-Location $KeyPianoRoot
try {
    if (-not (Test-Path (Join-Path $KeyPianoAssets 'fluidsynth/bin/libfluidsynth-3.dll'))) {
        throw 'Run scripts/setup_windows.ps1 first.'
    }
    Invoke-Checked 'uv' @('sync', '--frozen', '--python', '3.12')
    Invoke-Checked 'uv' @('run', '--frozen', 'python', 'scripts/fetch_assets.py')
    Invoke-Checked 'uv' @('run', '--frozen', 'python', '-c', 'import struct; assert struct.calcsize(chr(80)) == 8')
    $version = (Get-Content 'desktop/src-tauri/tauri.conf.json' -Raw | ConvertFrom-Json).version
    $engineVersion = Invoke-Checked 'uv' @('run', '--frozen', 'python', '-c', 'import keypiano; print(keypiano.__version__)')
    if ($engineVersion -ne $version) { throw 'Engine and desktop versions differ.' }
    Invoke-Checked 'uv' @('run', '--frozen', 'python', 'scripts/sanitize_assets.py', '--check')
    $engineDist = Join-Path $KeyPianoRoot 'desktop/engine-dist'
    $licenses = Join-Path $KeyPianoRoot 'build/third-party'
    foreach ($folder in @($engineDist, $licenses)) {
        if (Test-Path $folder) { Remove-Item -Recurse -Force $folder }
    }
    Invoke-Checked 'uv' @('run', '--frozen', 'python', 'scripts/collect_licenses.py', $licenses)
    Invoke-Checked 'uv' @('run', '--frozen', 'pyinstaller', '--noconfirm', '--clean',
        '--name', 'keypiano-engine', '--distpath', $engineDist,
        '--workpath', 'build/engine-windows', '--specpath', 'build/engine-windows',
        '--add-binary', "$KeyPianoAssets/fluidsynth/bin/*.dll;fluidsynth/bin",
        '--add-data', "$KeyPianoRoot/assets/audio/GeneralUser-GS.sf2;assets",
        '--add-data', "$licenses;licenses", '--paths', $KeyPianoRoot,
        '--collect-submodules', 'keypiano', '--hidden-import', 'link', '--hidden-import', '_link',
        '--exclude-module', 'pynput', '--exclude-module', 'tkinter', 'scripts/pyi_engine.py')

    # This self-test renders offline and checks Link/UDP, without installing a keyboard hook.
    $oldSelftest = $env:KEYPIANO_SELFTEST
    try {
        $env:KEYPIANO_SELFTEST = '1'
        Invoke-Checked (Join-Path $engineDist 'keypiano-engine/keypiano-engine.exe') @()
    } finally { $env:KEYPIANO_SELFTEST = $oldSelftest }

    $nsis = Join-Path $KeyPianoRoot 'desktop/src-tauri/target/x86_64-pc-windows-msvc/release/bundle/nsis'
    if (Test-Path $nsis) { Remove-Item -Recurse -Force $nsis }
    Push-Location 'desktop/src-tauri'
    try {
        Invoke-Checked 'cargo' @('tauri', 'build', '--bundles', 'nsis', '--target', 'x86_64-pc-windows-msvc')
    } finally { Pop-Location }
    $installer = @(Get-ChildItem (Join-Path $nsis '*-setup.exe'))
    if ($installer.Count -ne 1) { throw 'Expected exactly one NSIS installer.' }
    $output = Join-Path $KeyPianoRoot "dist/Typeboogie-$version-windows-x64"
    if (Test-Path $output) { Remove-Item -Recurse -Force $output }
    New-Item -ItemType Directory -Force $output | Out-Null
    Copy-Item ($installer[0].FullName) (Join-Path $output "Typeboogie-$version-windows-x64-setup.exe")
    Copy-Item -Recurse $licenses (Join-Path $output 'licenses')
    Copy-Item 'scripts/README-windows.txt' $output
    $zip = "$output.zip"
    if (Test-Path $zip) { Remove-Item $zip }
    Compress-Archive -Path "$output/*" -DestinationPath $zip
    Write-Host "Local Windows build: $zip"
} finally { Pop-Location }
