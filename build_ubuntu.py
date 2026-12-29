#!/usr/bin/env python3
"""Build on Ubuntu x64; output may share a folder with the Windows build."""
from pathlib import Path
import os
import shutil
import subprocess
import sys


def main():
    if not sys.platform.startswith('linux'):raise SystemExit('Run this builder on Ubuntu x64')
    root=Path(__file__).resolve().parent
    output=root/'ubuntu-build'
    deps=output/'build-deps'
    if not (deps/'PyInstaller').is_dir():subprocess.run([sys.executable,'-m','pip','install','--target',str(deps),'pyinstaller==6.22.3'],check=True)
    environment=dict(os.environ,PYTHONPATH=str(deps),PYINSTALLER_CONFIG_DIR=str(output/'cache'))
    command=[sys.executable,'-m','PyInstaller','--noconfirm','--onedir','--windowed',
        '--name','LinuxRemote','--contents-directory','_ubuntu',
        '--distpath',str(output/'dist'),'--workpath',str(output/'work'),'--specpath',str(output),
        '--exclude-module','numpy','--exclude-module','matplotlib','--exclude-module','scipy']
    for filename in ('board_server.py','viewer.html','drm_capture.py','display_probe.py','libaix_capture.so'):
        command+=['--add-data',str(root/filename)+':.']
    for filename in ('/usr/bin/adb','/lib/x86_64-linux-gnu/libSDL2-2.0.so.0',str(root/'runtime/libturbojpeg.so.0')):
        command+=['--add-binary',filename+':.']
    command.append(str(root/'launch.py'))
    subprocess.run(command,env=environment,check=True)
    destination=output/'dist/LinuxRemote'
    # Debian's ADB uses Android-specific shared libraries. Collect explicitly,
    # including dynamically loaded libraries not imported by the Python host.
    android=Path('/usr/lib/x86_64-linux-gnu/android')
    for library in android.glob('*.so*'):
        if library.is_file():shutil.copy2(library,destination/'_ubuntu'/library.name,follow_symlinks=True)
    licenses=destination/'licenses-ubuntu';licenses.mkdir(exist_ok=True)
    packages={'adb','libadb','android-libadb','android-libbase','android-liblog','android-libcutils',
        'android-libcrypto-utils','android-libboringssl','libsdl2-2.0-0','libturbojpeg',
        'libstdc++6','libssl3','libffi8','python3.10','python3-pil','python3-tk','tk8.6','tcl8.6','libtk8.6','libtcl8.6'}
    # Map the bundled shared libraries to installed distro package notices.
    listing=subprocess.run(['ldconfig','-p'],capture_output=True,text=True,check=True).stdout
    for line in listing.splitlines():
        fields=line.split()
        if '=>' not in fields or not (destination/'_ubuntu'/fields[0]).exists():continue
        result=subprocess.run(['dpkg-query','-S',fields[-1],str(Path(fields[-1]).resolve())],capture_output=True,text=True)
        for match in result.stdout.splitlines():
            packages.add(match.split(': ',1)[0].split(':',1)[0])
    for package in packages:
        notice=Path('/usr/share/doc')/package/'copyright'
        if not notice.is_file():notice=root/'runtime/unpacked/usr/share/doc'/package/'copyright'
        if notice.is_file():shutil.copy2(notice,licenses/(package+'.txt'))
    print('Built:',destination)


if __name__=='__main__':main()
