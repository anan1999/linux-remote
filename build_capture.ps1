param([string]$NdkRoot = "$env:LOCALAPPDATA\Android\Sdk\ndk",[string]$LinuxSysroot = '',[string]$TargetLibs = '')
$ErrorActionPreference = 'Stop'
$repo = Split-Path -Parent (Split-Path -Parent $PSScriptRoot)
$sysroot = if ($LinuxSysroot) { $LinuxSysroot } else { Join-Path $repo 'build\debian-sysroot' }
$target = if ($TargetLibs) { $TargetLibs } else { Join-Path $repo 'build\target-libs' }
$syslib = Join-Path $sysroot 'usr\aarch64-linux-gnu\lib'
$ndk = Get-ChildItem -LiteralPath $NdkRoot -Directory | Where-Object { Test-Path (Join-Path $_.FullName 'toolchains\llvm\prebuilt\windows-x86_64\bin\clang.exe') } | Sort-Object Name -Descending | Select-Object -First 1
if (-not $ndk) { throw 'Android NDK toolchain required for Linux AArch64 cross build' }
$tool = Join-Path $ndk.FullName 'toolchains\llvm\prebuilt\windows-x86_64\bin'
$object = Join-Path $PSScriptRoot 'drm_capture.o'
& (Join-Path $tool 'clang.exe') --target=aarch64-linux-gnu "--sysroot=$sysroot" -std=c11 -O3 -fPIC -Wall -Wextra -Werror `
    -isystem (Join-Path $sysroot 'usr\aarch64-linux-gnu\include') -isystem (Join-Path $sysroot 'usr\include') `
    -c (Join-Path $PSScriptRoot 'drm_capture.c') -o $object
if ($LASTEXITCODE) { throw 'Capture helper compilation failed' }
& (Join-Path $tool 'ld.lld.exe') -shared --allow-shlib-undefined -soname libaix_capture.so `
    -o (Join-Path $PSScriptRoot 'libaix_capture.so') $object `
    (Join-Path $target 'libdrm.so.2') (Join-Path $target 'libjpeg.so.62.3.0') `
    (Join-Path $syslib 'libc.so.6')
if ($LASTEXITCODE) { throw 'Capture helper link failed' }
& (Join-Path $tool 'llvm-readelf.exe') -d (Join-Path $PSScriptRoot 'libaix_capture.so') | Select-String 'NEEDED'
