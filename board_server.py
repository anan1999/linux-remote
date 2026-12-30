#!/usr/bin/env python3
"""ADB-only Weston screenshot remote. No third party Python modules required."""
import argparse
import subprocess
import select
import shutil
import fcntl
import hmac
import json
import os
from pathlib import Path
import signal
import struct
import threading
import time
import socket
import glob
import stat
from collections import deque
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from drm_capture import NativeCapture,CapturePacer,APP_VERSION

HEARTBEAT_INTERVAL=1


class ProcessWatch:
    """Optional compositor identity check; never starts or restarts services."""
    def __init__(self, pid, proc=Path('/proc')):
        self.path=proc/str(pid)/'stat'
        self.identity=self.read()
        self.failed=not bool(self.identity)

    def read(self):
        try:
            fields=self.path.read_text().rsplit(')',1)[1].split()
            return fields[19] if fields[0] not in ('Z','X') else None
        except (OSError,IndexError):return None

    def alive(self):
        self.failed=self.failed or self.read()!=self.identity
        return not self.failed


class CaptureLease:
    """One capture job per board, including across independent ADB hosts."""
    def __init__(self,path='/tmp/aix-linux-remote-capture.lock',timeout=2):
        self.fd=os.open(path,os.O_RDWR|os.O_CREAT|os.O_CLOEXEC|os.O_NOFOLLOW,0o600)
        try:
            info=os.fstat(self.fd)
            if info.st_uid!=os.geteuid() or not stat.S_ISREG(info.st_mode):
                raise RuntimeError('Capture lock is not owned by the capture user')
            deadline=time.monotonic()+timeout
            while True:
                try:fcntl.flock(self.fd,fcntl.LOCK_EX|fcntl.LOCK_NB);break
                except BlockingIOError:
                    if time.monotonic()>=deadline:
                        raise RuntimeError('Another Linux Remote capture is active; close its viewer before connecting')
                    time.sleep(.1)
        except BaseException:self.close();raise

    def close(self):
        if self.fd is not None:os.close(self.fd);self.fd=None


# Linux asm-generic ioctl ABI; uinput_user_dev remains supported by this BSP.
def iow(number):
    return 0x40045500 | number


class Input:
    def __init__(self):
        self.fd = os.open('/dev/uinput', os.O_WRONLY | os.O_NONBLOCK)
        self.held = set()
        self.absheld = set()
        self.absfd = None
        self.last = time.monotonic()
        try:
            for kind in (1, 2):
                fcntl.ioctl(self.fd, iow(100), kind)
            for code in list(range(1, 256)) + [272, 273, 274]:
                fcntl.ioctl(self.fd, iow(101), code)
            for code in (0, 1, 8):
                fcntl.ioctl(self.fd, iow(102), code)
            descriptor = struct.pack('80sHHHHI', b'AIX Linux Remote keyboard mouse', 3, 1, 1, 1, 0)
            os.write(self.fd, descriptor + bytes(64 * 4 * 4))
            fcntl.ioctl(self.fd, 0x5501)
            self.absfd = os.open('/dev/uinput', os.O_WRONLY | os.O_NONBLOCK)
            for kind in (1, 2, 3):
                fcntl.ioctl(self.absfd, iow(100), kind)
            for code in (272, 273, 274):
                fcntl.ioctl(self.absfd, iow(101), code)
            fcntl.ioctl(self.absfd, iow(102), 8)
            for code in (0, 1):
                fcntl.ioctl(self.absfd, iow(103), code)
            fcntl.ioctl(self.absfd, iow(110), 0)  # INPUT_PROP_POINTER
            maximum = [32767, 32767] + [0] * 62
            absolute = struct.pack('80sHHHHI', b'AIX Linux Remote absolute mouse', 3, 1, 2, 1, 0)
            os.write(self.absfd, absolute + struct.pack('64i', *maximum) + bytes(64 * 4 * 3))
            fcntl.ioctl(self.absfd, 0x5501)
            time.sleep(0.6)
        except BaseException:
            if self.absfd is not None:
                os.close(self.absfd)
            os.close(self.fd)
            raise

    def emit(self, kind, code, value, absolute=False):
        os.write(self.absfd if absolute else self.fd, struct.pack('@llHHi', 0, 0, kind, code, value))

    def sync(self, absolute=False):
        self.emit(0, 0, 0, absolute)

    def key(self, code, down, absolute=False):
        self.emit(1, code, int(down), absolute)
        self.sync(absolute)
        held = self.absheld if absolute else self.held
        (held.add if down else held.discard)(code)

    def pointer(self, x, y):
        self.emit(3, 0, round(x * 32767), True)
        self.emit(3, 1, round(y * 32767), True)
        self.sync(True)

    def release(self):
        for code in list(self.held):
            self.key(code, False)
        for code in list(self.absheld):
            self.key(code, False, True)

    def close(self):
        self.release()
        fcntl.ioctl(self.fd, 0x5502)
        os.close(self.fd)
        fcntl.ioctl(self.absfd, 0x5502)
        os.close(self.absfd)


class ViewOnly:
    def __init__(self):
        self.last = time.monotonic()
        self.held, self.absheld = set(), set()

    def release(self):
        pass

    close = release


class Remote:
    def __init__(self, token, html, card=None, connector=None, fps=30,max_size=1280,watch_pid=None,view_only=False):
        self.token, self.html = token, html
        self.desktop_watch=ProcessWatch(watch_pid) if watch_pid else None
        self.lease=CaptureLease()
        try:
            self.capture_backend = NativeCapture(card=card,connector=connector,max_size=max_size)
            self.input = ViewOnly() if view_only else Input()
            self.cpu_sample = (time.monotonic(), time.process_time())
            self.cpu_percent = None
        except BaseException:
            if hasattr(self,'capture_backend'):self.capture_backend.close()
            self.lease.close();raise
        self.lock = threading.Lock()
        self.frame = None
        self.error = ''
        self.captured = 0.0
        self.clients = time.monotonic()
        self.stop = threading.Event()
        self.worker = threading.Thread(target=self.capture_loop, daemon=True)
        self.condition = threading.Condition()
        self.sequence = 0
        self.packet = None
        self.samples = deque(maxlen=180)
        self.encode_ms = 0.0
        self.target_fps = fps
        self.pacer=CapturePacer()
        self.active_at=time.monotonic()
        self.wake=threading.Event()
        self.video_until=0.0
        self.effective_fps=float(fps)
        self.capture_attempts=0
        self.unchanged_frames=0
        self.capture_busy_since=0.0
        self.temperature=None
        self.thermal_worker=threading.Thread(target=self.thermal_loop,daemon=True)

    def thermal_loop(self):
        candidates=[]
        for name in glob.glob('/sys/class/thermal/thermal_zone*/temp'):
            try:kind=Path(name).with_name('type').read_text().strip().lower()
            except OSError:continue
            rank=0 if 'cpuss' in kind else 1 if 'cpu' in kind else 2 if 'soc' in kind else 3
            candidates.append((rank,name))
        paths=[name for _,name in sorted(candidates)[:2]]
        while not self.stop.is_set():
            values=[]
            for name in paths:
                try:
                    value=int(Path(name).read_text())
                    if 1000<=value<=150000:values.append(value)
                except (OSError,ValueError):pass
            self.temperature=max(values) if values else None
            # Keep the key-release watchdog independent of a blocked DRM ioctl.
            with self.lock:
                if not self.desktop_alive() or time.monotonic()-self.input.last>3:self.input.release()
            self.stop.wait(1)

    def desktop_alive(self):
        watch=getattr(self,'desktop_watch',None)
        return watch is None or watch.alive()

    @property
    def current_error(self):
        if not self.desktop_alive():
            return 'Desktop compositor exited; restore the board desktop, then reconnect'
        if self.capture_busy_since and time.monotonic()-self.capture_busy_since>3:
            return 'Capture stalled; reconnect the viewer to restart capture'
        return self.error

    def capture(self):
        started = time.monotonic_ns()
        self.capture_busy_since=time.monotonic()
        try:frame = self.capture_backend.frame()
        finally:self.capture_busy_since=0.0
        duration = time.monotonic_ns() - started
        with self.condition:
            self.capture_attempts+=1
            self.error=''
            if frame is None:
                self.unchanged_frames+=1
                return
            self.active_at=time.monotonic()
            self.frame = frame
            self.captured = time.time()
            self.sequence += 1
            self.encode_ms = duration / 1e6
            self.samples.append(time.monotonic())
            self.packet = (self.sequence, time.time_ns(), duration, frame)
            self.error = ''
            self.condition.notify_all()

    def capture_loop(self):
        failures=0
        while not self.stop.is_set():
            started = time.monotonic()
            cpu_started=time.thread_time()
            try:
                if not self.desktop_alive():
                    with self.lock:self.input.release()
                    self.stop.wait(.5)
                    continue
                hot=self.temperature is not None and self.temperature>=85000
                with self.lock:
                    if hot:
                        self.error = 'Board temperature >= 85 C; preview paused'
                        self.input.release()
                    if time.monotonic() - self.input.last > 3:
                        self.input.release()
                if hot:
                    self.stop.wait(2)
                    continue
                if started>=self.video_until:
                    self.stop.wait(.2)
                    continue
                # Native capture is independent of the input lock and never injects keys.
                self.capture()
                self.pacer.observe(time.thread_time()-cpu_started,time.monotonic()-started)
                failures=0
            except Exception as exc:
                with self.condition:
                    self.error = str(exc)
                failures+=1
                self.stop.wait(min(2,.1*2**min(failures-1,5)))
            interval=self.pacer.interval(self.target_fps,self.temperature,started-self.active_at)
            self.effective_fps=1/interval
            remaining=max(0,interval-(time.monotonic()-started))
            if started-self.active_at>=2:
                self.wake.wait(remaining)
                self.wake.clear()
            else:self.stop.wait(remaining)

    def event(self, event):
        with self.lock:
            self.clients = self.input.last = time.monotonic()
            kind = event.get('type')
            if isinstance(self.input, ViewOnly) and kind not in ('release','pulse','settings'):
                raise ValueError('View only')
            if not self.desktop_alive() and kind not in ('release','pulse','settings'):
                self.input.release()
                raise ValueError(self.current_error)
            if kind in ('key','button','pointer','wheel'):
                if time.monotonic()-self.active_at>=2:self.wake.set()
                self.active_at=time.monotonic()
            if kind == 'key':
                code = event.get('code')
                if type(code) is not int or code not in range(1, 256):
                    raise ValueError('Invalid Linux key code')
                self.input.key(code, bool(event.get('down')))
            elif kind == 'button':
                button = event.get('button')
                if type(button) is not int or button not in (0, 1, 2):
                    raise ValueError('Invalid mouse button')
                self.input.key({0: 272, 1: 274, 2: 273}[button], bool(event.get('down')))
            elif kind == 'move':
                for axis, name in enumerate(('dx', 'dy')):
                    value = event.get(name, 0)
                    if type(value) not in (int, float) or not -2048 <= value <= 2048:
                        raise ValueError('Invalid movement')
                    self.input.emit(2, axis, int(value))
                self.input.sync()
            elif kind == 'pointer':
                x, y = event.get('x'), event.get('y')
                if any(type(v) not in (int, float) or not 0 <= v <= 1 for v in (x, y)):
                    raise ValueError('Invalid pointer coordinates')
                button = event.get('button')
                if button is not None and (type(button) is not int or button not in (0, 1, 2)):
                    raise ValueError('Invalid mouse button')
                self.input.pointer(x, y)
                if button is not None:
                    self.input.key({0: 272, 1: 274, 2: 273}[button], bool(event.get('down')), True)
            elif kind == 'wheel':
                value = event.get('value', 0)
                if type(value) is not int or not -10 <= value <= 10:
                    raise ValueError('Invalid wheel')
                absolute = bool(event.get('absolute'))
                if absolute:
                    x, y = event.get('x'), event.get('y')
                    if any(type(v) not in (int, float) or not 0 <= v <= 1 for v in (x, y)):
                        raise ValueError('Invalid wheel coordinates')
                    self.input.pointer(x, y)
                self.input.emit(2, 8, value, absolute)
                self.input.sync(absolute)
            elif kind == 'release':
                self.input.release()
            elif kind == 'settings':
                if type(event.get('fps')) is not int or event['fps'] not in (30, 60):
                    raise ValueError('FPS must be 30 or 60')
                self.target_fps = event['fps']
            elif kind != 'pulse':
                raise ValueError('Unknown event')


def monitor_command():
    # Only inspect existing local sockets. Never autospawn a server or select a microphone.
    if not shutil.which('pactl') or not shutil.which('parec'):
        return None
    sockets = [f'/run/user/{os.geteuid()}/pulse/native', '/run/pulse/native']
    configured = os.environ.get('PULSE_SERVER','')
    if configured.startswith('unix:/'):
        sockets.insert(0, configured[5:])
    for path in dict.fromkeys(sockets):
        if not Path(path).is_socket():
            continue
        env = dict(os.environ, LC_ALL='C', PULSE_SERVER='unix:'+path)
        def query(*args):
            return subprocess.check_output(['pactl', *args], env=env, timeout=.7,
                stderr=subprocess.DEVNULL, text=True)
        try:
            sink = next(line.split(':',1)[1].strip() for line in query('info').splitlines()
                        if line.startswith('Default Sink:'))
            source = sink+'.monitor'
            if not any(line.split()[1:2]==[source] for line in query('list','short','sources').splitlines()):
                continue
            return (['parec','--raw','--device='+source,'--format=s16le','--rate=48000',
                     '--channels=2','--latency-msec=40'], env)
        except (OSError, subprocess.SubprocessError, StopIteration, ValueError):
            continue
    return None


def stream_playback(client,remote):
    if not getattr(remote,'audio_enabled',False):
        return client.reply(403,b'{}')
    if not remote.audio_lock.acquire(False):
        return client.reply(409,b'{}')
    child = None
    try:
        spec = monitor_command()
        if not spec:
            return client.reply(503,b'{}')
        try:
            child = subprocess.Popen(spec[0],env=spec[1],stdout=subprocess.PIPE,
                                     stdin=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
        except OSError:
            return client.reply(503,b'{}')
        client.send_response(200)
        client.send_header('Content-Type','application/x-pcm-s16le')
        client.send_header('Connection','close')
        client.send_header('Cache-Control','no-store')
        client.end_headers()
        client.close_connection = True
        client.connection.settimeout(1)
        while not remote.stop.is_set() and remote.desktop_alive():
            if not select.select([child.stdout],[],[],.25)[0]:
                if select.select([client.connection],[],[],0)[0]:
                    break
                continue
            block = os.read(child.stdout.fileno(),3840)
            if not block:
                break
            client.wfile.write(block)
    except OSError:
        pass
    finally:
        try:
            if child:
                child.stdout.close()
                child.terminate()
                try:child.wait(timeout=1)
                except subprocess.TimeoutExpired:child.kill();child.wait()
        finally:
            remote.audio_lock.release()


def handler(remote):
    class Handler(BaseHTTPRequestHandler):
        protocol_version = 'HTTP/1.1'
        def setup(self):
            super().setup()
            self.connection.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
            self.connection.settimeout(8)

        def log_message(self, *_):
            pass  # Never log credentials or input.

        def reply(self, status, data, content_type='application/json'):
            self.send_response(status)
            self.send_header('Content-Type', content_type)
            self.send_header('Cache-Control', 'no-store')
            self.send_header('X-Content-Type-Options', 'nosniff')
            self.send_header('Content-Length', str(len(data)))
            self.end_headers()
            try:
                self.wfile.write(data)
            except (BrokenPipeError, ConnectionResetError):
                pass

        def authenticated(self):
            return hmac.compare_digest(self.headers.get('Authorization', ''), 'Bearer ' + remote.token)

        def do_GET(self):
            if self.path == '/':
                return self.reply(200, remote.html, 'text/html; charset=utf-8')
            if not self.authenticated():
                return self.reply(401, b'{"error":"Unauthorized"}')
            remote.clients = time.monotonic()
            if self.path == '/audio':return stream_playback(self,remote)
            if self.path == '/stream':
                remote.video_until=time.monotonic()+2
                self.send_response(200)
                self.send_header('Content-Type', 'application/x-aix-jpeg-stream')
                self.send_header('Cache-Control', 'no-store')
                self.send_header('Connection', 'close')
                self.end_headers()
                self.close_connection = True
                sequence = 0
                try:
                    while not remote.stop.is_set():
                        with remote.condition:
                            remote.condition.wait_for(lambda: remote.sequence > sequence or remote.stop.is_set(), timeout=HEARTBEAT_INTERVAL)
                            packet = remote.packet if not remote.current_error else None
                        if remote.stop.is_set():break
                        if packet is None or packet[0] <= sequence:
                            # Also detect dead readers when capture is static/failing.
                            # Without this, every client reconnect leaves a waiting thread.
                            self.wfile.write(struct.pack('!IQQQ',0,sequence,time.time_ns(),0))
                            remote.clients=time.monotonic()
                            remote.video_until=time.monotonic()+2
                            continue
                        sequence, captured, duration, frame = packet
                        # One latest frame per client. Slow clients never build a frame queue.
                        self.wfile.write(struct.pack('!IQQQ', len(frame), sequence, captured, duration) + frame)
                        remote.clients = time.monotonic()
                        remote.video_until=time.monotonic()+2
                except OSError:
                    pass
                return
            if self.path == '/frame':
                remote.video_until=time.monotonic()+2
                if remote.frame is None or remote.current_error:
                    return self.reply(503, json.dumps({'error': remote.current_error or 'Waiting for screenshot'}).encode())
                return self.reply(200, remote.frame, 'image/jpeg')
            if self.path == '/status':
                if hasattr(remote, 'cpu_sample'):
                    with remote.lock:
                        now, cpu = time.monotonic(), time.process_time()
                        wall, previous = remote.cpu_sample
                        if now - wall >= 0.5:
                            remote.cpu_percent = round(100 * (cpu - previous) / (now - wall), 1)
                            remote.cpu_sample = now, cpu
                samples = list(remote.samples)
                fps = (len(samples)-1)/(samples[-1]-samples[0]) if len(samples)>1 and time.monotonic()-samples[-1]<2 else 0
                return self.reply(200, json.dumps({'captured': remote.captured, 'error': remote.current_error,
                    'mode': 'DRM direct capture / SIMD JPEG / latest-frame stream',
                    'fps': round(fps, 2), 'encode_ms': round(remote.encode_ms, 2),
                    'sequence': remote.sequence, 'target_fps': remote.target_fps,
                    'effective_fps': round(remote.effective_fps,2),'temperature':remote.temperature,
                    'capture_attempts':remote.capture_attempts,'unchanged_frames':remote.unchanged_frames,
                    'version':APP_VERSION,'cpu_percent':getattr(remote,'cpu_percent',None),
                    'width': remote.capture_backend.width, 'height': remote.capture_backend.height,
                    'held': sorted(remote.input.held | remote.input.absheld)}).encode())
            self.reply(404, b'{}')

        def do_POST(self):
            if not self.authenticated():
                return self.reply(401, b'{}')
            # JSON + bearer authorization prevents cross-origin form submissions.
            if self.headers.get('Content-Type') != 'application/json':
                return self.reply(415, b'{}')
            try:
                size = int(self.headers.get('Content-Length', '0'))
                if not 0 < size <= 1024 or self.path != '/input':
                    raise ValueError('Invalid request')
                event = json.loads(self.rfile.read(size))
                if not isinstance(event, dict):
                    raise ValueError('Expected object')
                remote.event(event)
                self.reply(200, b'{}')
            except (ValueError, TypeError) as exc:
                self.reply(400, json.dumps({'error': str(exc)}).encode())
    return Handler


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--port', type=int, default=0)
    parser.add_argument('--token-file', required=True)
    parser.add_argument('--port-file', required=True)
    parser.add_argument('--audio',action='store_true')
    parser.add_argument('--view-only',action='store_true')
    parser.add_argument('--watch-pid',type=int)
    parser.add_argument('--drm-card')
    parser.add_argument('--connector')
    parser.add_argument('--fps',type=int,choices=(30,60),default=30)
    parser.add_argument('--max-size',type=int,choices=(0,1280),default=1280)
    args = parser.parse_args()
    token = Path(args.token_file).read_text().strip()
    if len(token) < 32:
        raise ValueError('Token must have at least 32 characters')
    remote = Remote(token,Path(__file__).with_name('viewer.html').read_bytes(),args.drm_card,args.connector,args.fps,args.max_size,args.watch_pid,args.view_only)
    remote.audio_enabled=args.audio
    remote.audio_lock=threading.Lock()
    try:os.setpriority(os.PRIO_PROCESS,0,5)
    except OSError:pass
    server = ThreadingHTTPServer(('127.0.0.1', args.port), handler(remote))
    Path(args.port_file).write_text(str(server.server_address[1]))
    server.timeout = .5
    for sig in (signal.SIGTERM, signal.SIGINT):
        signal.signal(sig, lambda *_: remote.stop.set())
    remote.worker.start()
    remote.thermal_worker.start()
    try:
        while not remote.stop.is_set():
            server.handle_request()
            if time.monotonic() - remote.clients > 120:
                remote.stop.set()
    finally:
        remote.stop.set()
        if remote.audio_lock.acquire(timeout=2):remote.audio_lock.release()
        remote.worker.join(5)
        remote.thermal_worker.join(3)
        remote.input.close()
        if not remote.worker.is_alive():
            remote.capture_backend.close()
        server.server_close()
        remote.lease.close()


if __name__ == '__main__':
    main()
