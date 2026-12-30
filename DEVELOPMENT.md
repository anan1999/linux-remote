# Build and test

Use Python 3.10 or 3.11 with Tk on an x64 host. Install Pillow, ADB, SDL2 and libjpeg-turbo. On Ubuntu the runtime packages include python3-tk, python3-pil, adb, libsdl2-2.0-0 and libturbojpeg. On Windows place SDL2.dll and turbojpeg.dll in a runtime folder and pass that folder with --runtime-dir. ADB can come from PATH, the app directory or --adb.

## Target helper

Build against the target Linux ABI. On an ARM64 Linux development host with compatible development packages, run the following in the checkout and copy the resulting file beside launch.py on the computer.

    cc -std=c11 -O3 -fPIC -shared drm_capture.c -o libaix_capture.so -ldrm -ljpeg

Check the target dependencies using readelf -d. The expected JPEG soname is libjpeg.so.62. On Windows build_capture.ps1 can use NDK LLVM as a cross compiler with an explicit LinuxSysroot (Debian cross layout), TargetLibs (libdrm.so.2 and libjpeg.so.62.3.0) and NdkRoot (parent of the NDK versions). Do not link Android bionic libraries.

## Run

    python -m unittest discover -v
    python launch.py --diagnose
    python launch.py

The diagnostic command prints identifiers locally. Avoid posting its raw output. To select a board for a bounded view-only check use python launch.py --serial SERIAL --view-only --duration 10 --metrics-file metrics.json. Use a trusted board and check the active display before and after each trial.

## Android

For source runs, put scrcpy 3.3.1 on PATH. For the combined portable build, download scrcpy-win64-v3.3.1.zip and scrcpy-linux-x86_64-v3.3.1.tar.gz from [upstream](https://github.com/Genymobile/scrcpy/releases/tag/v3.3.1) into outputs/ along with [LICENSE](https://raw.githubusercontent.com/Genymobile/scrcpy/v3.3.1/LICENSE) as LICENSE-scrcpy.txt. The packager verifies both archives before extracting the approved file list.

## Portable builds

1. On Ubuntu x64 place the host libturbojpeg.so.0 in runtime/ and install system ADB, SDL2, Tk, Pillow and pip. Run python3 build_ubuntu.py. Archive with tar -C ubuntu-build/dist -czf ubuntu-portable.tar.gz LinuxRemote.
2. On Windows put the x64 libjpeg-turbo distribution under outputs/jpeg-runtime, including bin and doc. Run build.ps1 with -AdbFolder, -SdlFolder and the cross compiler options above. Both builds must use the same capture helper bytes.
3. Put ubuntu-portable.tar.gz under outputs/ on Windows. From a clean Git checkout run python combine_packages.py. It refuses an existing staging directory. When packaging from a private mirror, set LINUX_REMOTE_PUBLIC_COMMIT to the verified public source SHA. Verify RELEASE.json, both executables, Ubuntu execute bits and applicable third-party notices before distribution. Upload only `outputs/LinuxRemote-Windows-Ubuntu-x64.zip` to GitHub Releases. Keep this filename stable for the README download link and include its SHA-256 in the release notes.

The host test suite uses real TurboJPEG when available. Linux-only tests exercise loopback HTTP, input watchdog, ownership and compositor loss. The CI workflow checks code without requiring a board. Test static content, video overlays, unplug and reconnect, input release and temperature on the actual target before relying on a new BSP.
