"""Android sessions use an isolated scrcpy child and the launcher's ADB."""
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import time


def displays(text):
    found = {}
    for line in text.splitlines():
        match = re.search(r'DisplayInfo\{.*?\bdisplayId[ =]+(\d+)\b.*?\breal (\d+)\s*x\s*(\d+)', line)
        if match and 'state OFF' not in line:
            number, width, height = map(int, match.groups())
            if width and height:
                found[number] = dict(card='android', connector=f'Display {number}',
                                     width=width, height=height, display_id=number)
    if not found:
        return [dict(card='android', connector='Display 0', display_id=0, width=None, height=None)]
    return [found[key] for key in sorted(found)]


def executable(bundle):
    name = 'scrcpy.exe' if sys.platform == 'win32' else 'scrcpy'
    folder = 'android-windows' if sys.platform == 'win32' else 'android-ubuntu'
    candidate = Path(bundle) / folder / name
    if candidate.is_file():
        if not os.access(candidate, os.X_OK):
            raise RuntimeError('請允許執行 ' + str(candidate))
        return candidate.resolve()
    path = shutil.which(name)
    if path:
        return Path(path).resolve()
    raise RuntimeError('找不到 scrcpy，請完整解壓可攜包或安裝 scrcpy 3.3.1。')


def command(binary, args):
    number = getattr(args, 'display_id', 0)
    if type(number) is not int or number < 0:
        raise ValueError('Invalid Android display ID')
    cmd = [str(binary), '--serial='+args.serial, '--display-id='+str(number),
           '--max-fps='+str(args.fps), '--window-title=Linux Remote · Android']
    if getattr(args, 'audio', True):
        cmd.extend(['--audio-source=output','--audio-codec=raw'])
    else:
        cmd.append('--no-audio')
    if args.max_size:
        cmd.append('--max-size='+str(args.max_size))
    if args.view_only:
        cmd.append('--no-control')
    if args.duration:
        cmd.append('--time-limit='+str(args.duration))
    return cmd


def run_android(args, adb, bundle, ui=None):
    binary = executable(bundle)
    env = dict(os.environ, ADB=str(Path(adb).resolve()))
    if sys.platform.startswith('linux') and getattr(sys, 'frozen', False):
        if 'LD_LIBRARY_PATH_ORIG' in env:
            env['LD_LIBRARY_PATH'] = env['LD_LIBRARY_PATH_ORIG']
        else:
            env.pop('LD_LIBRARY_PATH', None)
        # The packaged Debian adb needs its private shared libraries.
        if Path(adb).parent == Path(sys._MEIPASS):
            env['LD_LIBRARY_PATH'] = str(Path(adb).parent)
    server = binary.with_name('scrcpy-server')
    if server.is_file():
        env['SCRCPY_SERVER_PATH'] = str(server)
    with tempfile.TemporaryDirectory() as logs, open(Path(logs)/'session.log','w+b') as log:
        child = subprocess.Popen(command(binary, args), env=env, cwd=binary.parent,
                                 stdout=log, stderr=subprocess.STDOUT,
                                 creationflags=subprocess.CREATE_NO_WINDOW if sys.platform=='win32' else 0)
        try:
            if ui:
                ui.connected()
                ui.status.set('Android · scrcpy · ' + args.connector)
                ui.stats.set('Android · 嘗試將裝置聲音轉到電腦，裝置端可能靜音。' if getattr(args,'audio',True) else 'Android · 不轉送音訊')
            next_check = time.monotonic()+1
            while child.poll() is None:
                if ui and getattr(args,'audio',True) and time.monotonic() >= next_check:
                    next_check = time.monotonic()+3
                    with open(log.name, 'rb') as reader:
                        reader.seek(max(0, os.fstat(reader.fileno()).st_size-8192))
                        lines=reader.read().decode('utf8','replace').lower().splitlines()
                    if any('audio' in line and any(w in line for w in ('error','disabled','failed','not supported','unsupported')) for line in lines):
                        ui.stats.set('Android 音訊不可用，請確認系統版本與 USB 偵錯權限。影像可繼續使用。')
                    elif any('audio:' in line for line in lines):
                        ui.stats.set('Android · 音訊已開啟，裝置端可能靜音。')
                if ui:
                    action, fps = ui.poll()
                    if action:
                        return action
                    if fps:
                        ui.status.set('按「切換裝置／螢幕」套用新的 Android 更新率。')
                time.sleep(.05)
            if child.returncode:
                log.seek(max(0, log.tell()-1500))
                raise RuntimeError('scrcpy 啟動失敗或連線中斷\n'+log.read().decode('utf8','replace'))
            return ('disconnect', None)
        finally:
            if child.poll() is None:
                child.terminate()
                try:
                    child.wait(timeout=3)
                except subprocess.TimeoutExpired:
                    child.kill()
                    child.wait()
