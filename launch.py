#!/usr/bin/env python3
"""Run from Windows with Python 3 and adb on PATH; Ctrl+C stops the session."""
import argparse
import os
import json
import http.client
from pathlib import Path
import secrets
import shlex
import subprocess
import sys
import tempfile
import time
import threading
import urllib.error
import urllib.request
import webbrowser
from device_support import discover, resolve_adb, resolve_runtime, probe_device,restore_forward
from drm_capture import APP_VERSION
from android_backend import run_android, executable


def dialog_available():
    return getattr(sys,'frozen',False) and (sys.platform=='win32' or bool(os.environ.get('DISPLAY')))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--version',action='version',version=APP_VERSION)
    parser.add_argument('--serial', help='ADB serial; auto-detect when omitted')
    parser.add_argument('--adb', help='Optional adb executable path')
    parser.add_argument('--config', type=Path, help='Optional JSON settings file')
    parser.add_argument('--runtime-dir', help='Optional directory containing SDL2.dll and turbojpeg.dll')
    parser.add_argument('--drm-card', help='DRM card path; auto-detect when omitted')
    parser.add_argument('--display-id',type=int,default=0)
    parser.add_argument('--connector', help='Output connector, e.g. DSI-1 / HDMI-A-1 / DP-1')
    parser.add_argument('--port', type=int, help='Windows TCP port; default automatically allocated')
    parser.add_argument('--diagnose', action='store_true', help='Read-only board capability check; no deployment')
    parser.add_argument('--no-browser', action='store_true')
    parser.add_argument('--web', action='store_true', help='Use browser viewer instead of native window')
    parser.add_argument('--duration', type=int, default=0, help='Stop after N seconds (0: Ctrl+C)')
    parser.add_argument('--save-frame', type=Path, help='Save one verified PNG for diagnostics')
    parser.add_argument('--verify-input', action='store_true', help='Bounded kernel event and lost-heartbeat checks')
    parser.add_argument('--metrics-file', type=Path, help='Write native receive/render FPS diagnostics')
    parser.add_argument('--benchmark-seconds', type=int, default=0, help='Measure stream reception and input round trip')
    parser.add_argument('--fps',type=int,choices=(30,60),default=30)
    parser.add_argument('--max-size',type=int,choices=(0,1280),default=1280)
    parser.add_argument('--no-audio',dest='audio',action='store_false')
    parser.add_argument('--view-only',action='store_true')
    if sys.stdout is None and '--version' in sys.argv[1:]:
        return
    args = parser.parse_args()
    root = Path(__file__).resolve().parent
    bundle = Path(sys.executable).parent if getattr(sys,'frozen',False) else root
    config_path=args.config or bundle/'linux-remote.json'
    if args.config or config_path.exists():
        settings=json.loads(config_path.read_text(encoding='utf-8-sig'))
        if not isinstance(settings,dict) or set(settings)-{'serial','adb','port','drm_card','connector','runtime_dir'}:
            raise ValueError('Config accepts serial, adb, port, drm_card, connector and runtime_dir only')
        for name in ('serial','adb','port','drm_card','connector','runtime_dir'):
            if getattr(args,name) is None:setattr(args,name,settings.get(name))
    args.port=0 if args.port is None else args.port
    if type(args.port) is not int or not (args.port==0 or 1024<=args.port<=65535) or args.duration<0 or args.benchmark_seconds<0:
        parser.error('Use port 0 (auto) or 1024..65535 and nonnegative durations')
    for name in ('serial','adb','drm_card','connector','runtime_dir'):
        if getattr(args,name) is not None and not isinstance(getattr(args,name),str):
            raise ValueError('Config '+name+' must be a string or null')
    adb=resolve_adb(bundle,args.adb)

    ui=None
    def adb_call(*command,check=True,timeout=20):
        def invoke():
            return subprocess.run([adb,*command],capture_output=True,text=True,check=check,timeout=timeout,
                creationflags=subprocess.CREATE_NO_WINDOW if sys.platform=='win32' else 0)
        if ui is not None and threading.current_thread() is threading.main_thread():return ui.wait(invoke)
        return invoke()

    interactive=not (args.view_only or args.no_browser or args.web or args.diagnose or args.serial or args.connector or args.drm_card or args.benchmark_seconds or args.verify_input)
    if interactive:
        from launcher_ui import LauncherUI,Cancelled
        ui=LauncherUI(adb_call,(root/'display_probe.py').read_text(encoding='utf-8-sig'))
        choice=None
        try:
            while not ui.closed:
                choice=choice or ui.select()
                if choice is None:break
                for name,value in choice.items():setattr(args,name,value)
                args.port=0
                ui.begin(choice)
                action=None
                try:
                    args.serial,info=discover(adb_call,args.serial)
                    ui.check_cancel()
                    if info['system']!=choice['platform']:
                        raise RuntimeError('裝置類型已變更，請重新整理。')
                    if info['system']=='Android':
                        action=run_android(args,adb,bundle,ui)
                    else:
                        runtime=resolve_runtime(bundle,args.runtime_dir)
                        action=run_session(args,info,root,adb,adb_call,runtime,ui)
                except Cancelled:pass
                except Exception as exc:ui.error(exc)
                finally:
                    error_text=ui.status.get()
                    ui.ended()
                    if action is None and not ui.closed:ui.status.set(error_text)
                choice=None
                if action and action[0]=='close':ui.close()
                elif action and action[0]=='reconnect':choice=action[1]
        finally:ui.destroy()
        return
    args.serial,info=discover(adb_call,args.serial)
    if info['system']=='Android' and args.diagnose:info['scrcpy']=executable(bundle).name
    if args.diagnose:
        report=json.dumps({'serial':args.serial,'capabilities':info,
            'note':'Read-only preflight passed. Actual mirroring requires a connection.'},indent=2)
        print(report)
        if dialog_available() and sys.stdout is None:
            from tkinter import messagebox
            messagebox.showinfo('Linux remote capability check',report)
        return
    if info['system']=='Android':
        if any((args.web,args.no_browser,args.drm_card,args.connector,args.benchmark_seconds,args.verify_input,args.save_frame,args.metrics_file)):
            parser.error('Linux capture options are unavailable for Android')
        return run_android(args,adb,bundle)
    if args.drm_card and args.drm_card not in info['cards']:
        raise RuntimeError('Requested DRM card was not found: '+args.drm_card)
    runtime=None
    if not args.no_browser and not args.web:runtime=resolve_runtime(bundle,args.runtime_dir)

    return run_session(args,info,root,adb,adb_call,runtime)


def run_session(args,info,root,adb,adb_call,runtime,ui=None):
    def run(*command, check=True):
        return adb_call('-s',args.serial,*command,check=check)

    args.view_only = args.view_only or not info.get('uinput') or info.get('uid') != 0
    if args.view_only and args.verify_input:
        raise RuntimeError('Input verification requires a control session')
    token = secrets.token_urlsafe(32)
    remote = info['temporary']+'/aix-linux-remote-' + secrets.token_hex(6)
    pid = None
    forwarded = False
    url = None
    input_connection = None
    input_lock = threading.Lock()
    forward_lock=threading.Lock();session_closing=threading.Event();last_repair=0.0

    def request(path, body=None):
        if ui is not None and threading.current_thread() is threading.main_thread():
            return ui.wait(lambda:request(path,body))
        data = json.dumps(body).encode() if body is not None else None
        if path=='/input' and data is not None:
            with input_lock:
                try:
                    input_connection.request('POST',path,body=data,
                        headers={'Authorization':'Bearer '+token,'Content-Type':'application/json'})
                    response=input_connection.getresponse();result=response.read()
                    if response.status!=200:
                        raise RuntimeError('Input rejected: HTTP '+str(response.status))
                    return result
                except Exception:
                    input_connection.close()
                    raise
        req = urllib.request.Request(url + path, data=data,
            headers={'Authorization': 'Bearer ' + token, 'Content-Type': 'application/json'})
        with urllib.request.urlopen(req, timeout=3) as response:
            return response.read()

    def open_stream():
        nonlocal last_repair
        def connect():
            return urllib.request.urlopen(urllib.request.Request(url + '/stream',
                headers={'Authorization':'Bearer '+token}),timeout=3)
        try:return connect()
        except (urllib.error.URLError,OSError):
            with forward_lock:
                if session_closing.is_set() or time.monotonic()-last_repair<3:raise
                last_repair=time.monotonic()
                if not restore_forward(adb_call,args.serial,args.port,int(port),pid,remote):raise
                if session_closing.is_set():raise ConnectionAbortedError('Session closed')
                print('ADB tunnel restored for the existing capture session.',flush=True)
            return connect()

    try:
        if ui:ui.check_cancel()
        if info['temperature'] is not None and info['temperature']>=85000:
            raise RuntimeError('Board temperature >= 85 C; allow it to cool before remote preview')
        initial = [info.get(name) for name in ('weston_pid',)]
        if args.port and any(line.split()[1:2] == ['tcp:' + str(args.port)]
               for line in run('forward', '--list').stdout.splitlines()):
            raise RuntimeError('ADB port already forwarded; stop the other session or use --port')
        print('Device:',args.serial,'| Weston PID:',info['weston_pid'],'| Temperature:',
            str(info['temperature']/1000)+' C' if info['temperature'] is not None else 'unavailable',flush=True)
        run('shell', 'mkdir -m 700 ' + remote)
        for name in ('board_server.py', 'viewer.html', 'drm_capture.py', 'libaix_capture.so'):
            run('push', str(root / name), remote + '/' + name)
            if ui:ui.check_cancel()
        with tempfile.TemporaryDirectory(prefix='aix-remote-') as directory:
            credential = Path(directory) / 'token'
            credential.write_text(token)
            run('push', str(credential), remote + '/token')
        run('shell', 'chmod 600 ' + remote + '/token')
        command=['python3',remote+'/board_server.py','--port','0','--port-file',remote+'/port',
                 '--token-file',remote+'/token','--fps',str(args.fps),'--max-size',str(args.max_size)]
        if args.audio and not (args.web or args.no_browser):command.append('--audio')
        if args.view_only:command.append('--view-only')
        compositor=str(info.get('weston_pid','')).strip()
        if compositor.isdecimal() and int(compositor)>1:
            command+=['--watch-pid',compositor]
        for name in ('drm_card','connector'):
            if getattr(args,name):command+=['--'+name.replace('_','-'),getattr(args,name)]
        result = run('shell','nohup '+shlex.join(command)+' >'+remote+'/server.log 2>&1 </dev/null & echo $!')
        pid = int(result.stdout.strip())
        if pid<=1:raise RuntimeError('Invalid remote process ID')
        if ui:ui.check_cancel()
        deadline=time.monotonic()+10
        while True:
            port=run('shell','cat '+remote+'/port',check=False).stdout.strip()
            if port.isdigit():break
            if time.monotonic()>deadline or run('shell','test -d /proc/'+str(pid),check=False).returncode:
                diagnostic=run('shell','cat '+remote+'/server.log',check=False).stdout.strip()
                raise RuntimeError('Linux capture could not start: '+diagnostic)
            time.sleep(.2)
        forward=run('forward','--no-rebind','tcp:'+str(args.port),'tcp:'+port)
        if args.port==0:args.port=int(forward.stdout.strip())
        forwarded = True
        url='http://127.0.0.1:'+str(args.port)
        input_connection=http.client.HTTPConnection('127.0.0.1',args.port,timeout=3)
        if ui:ui.check_cancel()
        deadline = time.monotonic() + 18
        capture_error=''
        while True:
            try:
                frame = request('/frame')
                if not frame.startswith(b'\xff\xd8'):
                    raise RuntimeError('Invalid screenshot response')
                break
            except (urllib.error.URLError, TimeoutError, ConnectionError) as exc:
                if isinstance(exc,urllib.error.HTTPError):
                    try:capture_error=json.loads(exc.read()).get('error','')
                    except (ValueError,AttributeError):pass
                if time.monotonic() > deadline:
                    raise RuntimeError('No desktop frame received within 18 seconds. '+capture_error)
                time.sleep(.4)
        if args.save_frame:
            args.save_frame.parent.mkdir(parents=True, exist_ok=True)
            if args.save_frame.suffix.lower()=='.png':
                import io
                from PIL import Image
                Image.open(io.BytesIO(frame)).save(args.save_frame)
            else:
                args.save_frame.write_bytes(frame)
        status = json.loads(request('/status'))
        request('/input',{'type':'settings','fps':args.fps})
        if ui:ui.check_cancel()
        print('Desktop JPEG received:', len(frame), 'bytes |', status['mode'], flush=True)
        if args.benchmark_seconds:
            from stream_protocol import read_frame
            times, sizes, encode, roundtrips, sequences = [], [], [], [], []
            started = time.monotonic()
            with open_stream() as stream:
                while time.monotonic()-started < args.benchmark_seconds:
                    data, details = read_frame(stream)
                    if data is None:continue
                    times.append(time.monotonic()); sizes.append(len(data))
                    encode.append(details['encode_ms']); sequences.append(details['sequence'])
                    if len(times)%60==0:
                        ping=time.monotonic();request('/input',{'type':'pulse'})
                        roundtrips.append((time.monotonic()-ping)*1000)
            result={'received_fps':(len(times)-1)/(times[-1]-times[0]) if len(times)>1 else 0,'frames':len(times),
                'average_bytes':sum(sizes)/len(sizes) if sizes else 0,'capture_encode_ms':sum(encode)/len(encode) if encode else 0,
                'input_roundtrip_ms':sum(roundtrips)/len(roundtrips) if roundtrips else None,
                'stream_skipped_frames':sequences[-1]-sequences[0]+1-len(sequences) if sequences else 0,
                'width':status['width'],'height':status['height']}
            print(json.dumps(result,indent=2),flush=True)
            if args.metrics_file:
                args.metrics_file.parent.mkdir(parents=True,exist_ok=True)
                args.metrics_file.write_text(json.dumps(result,indent=2))
            if args.no_browser:return
        if args.verify_input:
            for path, body, expected in (('/status', None, 401),
                    ('/input', {'type': 'key', 'code': 9999, 'down': True}, 400)):
                headers = {'Content-Type': 'application/json'}
                if body is not None:
                    headers['Authorization'] = 'Bearer ' + token
                req = urllib.request.Request(url + path,
                    data=json.dumps(body).encode() if body is not None else None, headers=headers)
                try:
                    urllib.request.urlopen(req, timeout=8).close()
                    raise RuntimeError('Request unexpectedly accepted')
                except urllib.error.HTTPError as exc:
                    if exc.code != expected:
                        raise
            print('Verified: unauthorized requests and invalid input rejected.', flush=True)
            # Observe the virtual device's actual evdev events, not just HTTP success.
            probe = """import glob,os,select,struct,time
paths=[p for p in glob.glob('/sys/class/input/event*/device/name') if open(p).read().strip()=='AIX Linux Remote keyboard mouse']
assert len(paths)==1,paths
fd=os.open('/dev/input/'+paths[0].split('/')[4],os.O_RDONLY|os.O_NONBLOCK)
print('READY',flush=True)
end=time.monotonic()+12; events=[]; size=struct.calcsize('@llHHi')
while time.monotonic()<end:
 if select.select([fd],[],[],.2)[0]:
  data=os.read(fd,size*128)
  for pos in range(0,len(data),size):
   _,_,kind,code,value=struct.unpack('@llHHi',data[pos:pos+size]);events.append([kind,code,value])
  if [1,42,0] in events and [2,0,4] in events:break
os.close(fd)
assert [1,42,1] in events and [1,42,0] in events and [2,0,4] in events,events
print('KERNEL_INPUT_PASS',flush=True)
"""
            with tempfile.TemporaryDirectory(prefix='aix-probe-') as directory:
                probe_file = Path(directory) / 'probe.py'
                probe_file.write_text(probe)
                run('push', str(probe_file), remote + '/probe.py')
            observer = subprocess.Popen([adb, '-s', args.serial, 'shell', 'python3', remote + '/probe.py'],
                                        stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                                        creationflags=subprocess.CREATE_NO_WINDOW if sys.platform=='win32' else 0)
            try:
                time.sleep(.7)
                request('/input', {'type': 'key', 'code': 42, 'down': True})
                request('/input', {'type': 'move', 'dx': 4, 'dy': 0})
                # No pulse/release: watchdog must emit Shift-up itself.
                output, errors = observer.communicate(timeout=16)
                if observer.returncode or 'KERNEL_INPUT_PASS' not in output:
                    raise RuntimeError('Kernel input verification failed: ' + output + errors)
                request('/input', {'type': 'move', 'dx': -4, 'dy': 0})
                request('/input', {'type': 'release'})
                print('Verified: kernel keyboard/mouse events and automatic key release after lost heartbeat.', flush=True)
            finally:
                if observer.poll() is None:
                    observer.kill()
                    observer.communicate()
                request('/input', {'type': 'release'})
        print('Viewer:', url, '| Keep this window open. Ctrl+C stops remote control.', flush=True)
        if not args.no_browser and not args.web:
            from native_sdl import run_viewer
            if ui:ui.connected()
            def open_audio():
                return urllib.request.urlopen(urllib.request.Request(url+'/audio',
                    headers={'Authorization':'Bearer '+token}),timeout=3)
            return run_viewer(request,open_stream,args.serial,frame,args.duration,args.metrics_file,runtime,ui,args.fps,args.view_only,
                              open_audio=open_audio if args.audio else None)
        if not args.no_browser:
            webbrowser.open(url + '/#' + token)
        started = time.monotonic()
        while not args.duration or time.monotonic() - started < args.duration:
            time.sleep(1)
            # Detect a disconnected board or crashed server without forcing captures.
            if not run('shell', 'test -d /proc/' + str(pid), check=False).returncode == 0:
                raise RuntimeError('Board remote process stopped')
    except KeyboardInterrupt:
        print('\nStopping remote control...', flush=True)
    finally:
        session_closing.set()
        if forwarded:
            try:
                request('/input', {'type': 'release'})
            except Exception:
                pass
        if input_connection:input_connection.close()
        if pid:
            # Unique directory and checked command line prevent killing another task.
            try:
                command = run('shell', 'cat /proc/' + str(pid) + '/cmdline', check=False).stdout
                if remote + '/board_server.py' in command:
                    run('shell', 'kill -TERM ' + str(pid), check=False)
                    time.sleep(1)
                log = run('shell', 'cat ' + remote + '/server.log', check=False).stdout.strip()
                if log:
                    print('Board diagnostic:', log)
            except Exception as exc:
                print('Cleanup unavailable:', type(exc).__name__)
        try:
            if forwarded:
                with forward_lock:run('forward', '--remove', 'tcp:' + str(args.port), check=False)
            # Remove only this session's known files, never the release or screenshots.
            run('shell', 'rm -f ' + ' '.join(remote + '/' + name for name in
                ('board_server.py', 'viewer.html', 'drm_capture.py', 'libaix_capture.so', 'token', 'server.log', 'probe.py','port'))
                + '; rm -f ' + remote + '/__pycache__/drm_capture.cpython-*.pyc; rmdir ' + remote + '/__pycache__ 2>/dev/null; rmdir ' + remote, check=False)
            if pid:
                final_info=probe_device(adb_call,args.serial)
                final=[final_info.get(name) for name in ('weston_pid',)]
                if final == initial:
                    print('Verified: compositor process unchanged.', flush=True)
                else:
                    print('Display state differs from startup:', final, flush=True)
        except Exception as exc:
            print('Device cleanup could not finish; reconnect the board:', type(exc).__name__)


if __name__ == '__main__':
    try:
        main()
    except Exception as exc:
        if dialog_available():
            from tkinter import messagebox
            messagebox.showerror('Linux Remote',str(exc))
        else:
            raise
