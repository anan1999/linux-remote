param([Parameter(Mandatory=$true)][string]$AdbFolder,[string]$SdlFolder='',
      [string]$NdkRoot='',[string]$LinuxSysroot='',[string]$TargetLibs='')
if (-not $SdlFolder) { $SdlFolder=$AdbFolder }
$ErrorActionPreference = 'Stop'
$output = Join-Path $PSScriptRoot 'outputs'
$captureOptions=@{}
foreach ($name in @('NdkRoot','LinuxSysroot','TargetLibs')) {
    if ($PSBoundParameters.ContainsKey($name)) { $captureOptions[$name]=$PSBoundParameters[$name] }
}
& (Join-Path $PSScriptRoot 'build_capture.ps1') @captureOptions
$deps = Join-Path $output 'build-deps'
if (-not (Test-Path -LiteralPath (Join-Path $deps 'PyInstaller'))) {
    & python -m pip install --target $deps 'pyinstaller==6.22.3'
    if ($LASTEXITCODE -ne 0) { throw 'PyInstaller setup failed' }
}
$previousPythonPath = $env:PYTHONPATH
$previousInstallerCache = $env:PYINSTALLER_CONFIG_DIR
try {
    $env:PYTHONPATH = $deps
    $env:PYINSTALLER_CONFIG_DIR = Join-Path $output 'pyinstaller-cache'
    & python -m PyInstaller --noconfirm --onedir --windowed --name linux-scrcpy `
        --exclude-module numpy --exclude-module matplotlib --exclude-module scipy `
        --distpath (Join-Path $output 'dist') --workpath (Join-Path $output 'pyinstaller-work') `
        --specpath $output --add-data "$(Join-Path $PSScriptRoot 'board_server.py');." `
        --add-data "$(Join-Path $PSScriptRoot 'viewer.html');." `
        --add-data "$(Join-Path $PSScriptRoot 'drm_capture.py');." `
        --add-data "$(Join-Path $PSScriptRoot 'display_probe.py');." `
        --add-data "$(Join-Path $PSScriptRoot 'libaix_capture.so');." (Join-Path $PSScriptRoot 'launch.py')
    if ($LASTEXITCODE -ne 0) { throw 'Packaging failed' }
    $destination = Join-Path $output 'dist\linux-scrcpy'
    foreach ($name in @('adb.exe','AdbWinApi.dll','AdbWinUsbApi.dll')) {
        Copy-Item -LiteralPath (Join-Path $AdbFolder $name) -Destination $destination
    }
    if (Test-Path (Join-Path $AdbFolder 'NOTICE.txt')) {
        Copy-Item -LiteralPath (Join-Path $AdbFolder 'NOTICE.txt') -Destination (Join-Path $destination 'NOTICE-adb.txt')
    }
    foreach ($doc in @('DEVELOPMENT.md','THIRD_PARTY.md')) {
        Copy-Item -LiteralPath (Join-Path $PSScriptRoot $doc) -Destination $destination
    }
    Copy-Item -LiteralPath (Join-Path $SdlFolder 'SDL2.dll') -Destination $destination
    $pythonLicense = python -c "import sys; print(sys.base_prefix + '/LICENSE.txt')"
    $pillowLicense = python -c "import importlib.metadata as m; print(next(f.locate() for f in m.files('pillow') if f.name=='LICENSE'))"
    Copy-Item -LiteralPath $pythonLicense -Destination (Join-Path $destination 'LICENSE-Python.txt')
    Copy-Item -LiteralPath $pillowLicense -Destination (Join-Path $destination 'LICENSE-Pillow.txt')
    $jpegRuntime = Join-Path $output 'jpeg-runtime'
    Copy-Item -LiteralPath (Join-Path $jpegRuntime 'bin\turbojpeg.dll') -Destination $destination
    Copy-Item -LiteralPath (Join-Path $jpegRuntime 'doc\LICENSE.md') -Destination (Join-Path $destination 'LICENSE-libjpeg-turbo.md')
    Copy-Item -LiteralPath (Join-Path $jpegRuntime 'doc\README.ijg') -Destination $destination
    Copy-Item -LiteralPath (Join-Path $PSScriptRoot 'LICENSE') -Destination $destination
    Copy-Item -LiteralPath (Join-Path $PSScriptRoot 'README.md') -Destination $destination
    Copy-Item -LiteralPath (Join-Path $PSScriptRoot 'linux-remote.example.json') -Destination $destination
    Write-Output "Built: $destination"
} finally {
    $env:PYTHONPATH = $previousPythonPath
    $env:PYINSTALLER_CONFIG_DIR = $previousInstallerCache
}
