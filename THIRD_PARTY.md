# Third-party components

The MIT license covers Linux Remote's own source. The repository contains no SDK, firmware, device libraries or prebuilt executables.

* The host uses Python, Tcl/Tk, Pillow, SDL2 and libjpeg-turbo. Packaging uses PyInstaller.
* The USB transport uses ADB. Supply an authorized platform-tools installation or distribution package.
* The target uses Linux DRM/KMS, libdrm, glibc and the libjpeg ABI. The optional H.264 decoder uses PyAV and FFmpeg.
* The hardware encoding experiment additionally depends on a compatible Qualcomm image and GStreamer plug-ins. No vendor SDK or vendor plug-ins are included.

When distributing a binary, check the exact components in that build and include the applicable notices and source offers. The MIT grant does not relicense dependencies.
