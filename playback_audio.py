"""Bounded PCM reader. Only the viewer thread touches SDL audio devices."""
import ctypes as C
import queue
import http.client
import threading
import urllib.error

BLOCK = 3840  # 20 ms, stereo, 48 kHz, signed little-endian 16-bit
LABELS = {'off':'靜音', 'waiting':'音訊連線中', 'playing':'音訊串流中',
          'source':'板端無播放監聽來源', 'device':'電腦音訊輸出不可用', 'retry':'音訊重連中'}


class Spec(C.Structure):
    _fields_ = [('freq', C.c_int), ('format', C.c_uint16), ('channels', C.c_uint8),
                ('silence', C.c_uint8), ('samples', C.c_uint16), ('padding', C.c_uint16),
                ('size', C.c_uint32), ('callback', C.c_void_p), ('userdata', C.c_void_p)]


class Playback:
    def __init__(self, api, connect):
        self.connect = connect
        self.device = 0
        self.blocks = queue.Queue(4)
        self.stop = threading.Event()
        self.worker = None
        self.state = 'off'
        self.count = self.drops = 0
        if not connect:
            return
        u = C.c_uint32
        self.open = api('SDL_OpenAudioDevice', u, C.c_char_p, C.c_int, C.POINTER(Spec), C.POINTER(Spec), C.c_int)
        self.pause = api('SDL_PauseAudioDevice', None, u, C.c_int)
        self.size = api('SDL_GetQueuedAudioSize', u, u)
        self.clear = api('SDL_ClearQueuedAudio', None, u)
        self.send = api('SDL_QueueAudio', C.c_int, u, C.c_void_p, u)
        self.shutdown = api('SDL_CloseAudioDevice', None, u)
        self.init = api('SDL_InitSubSystem', C.c_int, u)
        self.state = 'waiting'
        self.worker = threading.Thread(target=self.read, name='playback-pcm', daemon=True)
        self.worker.start()

    def read(self):
        while not self.stop.is_set():
            try:
                with self.connect() as stream:
                    if stream.headers.get('Content-Type') != 'application/x-pcm-s16le':
                        self.state = 'source'
                        return
                    while not self.stop.is_set():
                        data = stream.read(BLOCK)
                        if len(data) != BLOCK:
                            break
                        if self.blocks.full():
                            try:
                                self.blocks.get_nowait()
                                self.drops += 1
                            except queue.Empty:
                                pass
                        self.blocks.put_nowait(data)
            except urllib.error.HTTPError as exc:
                exc.close()
                if exc.code in (401, 403, 404, 503):
                    self.state = 'source'
                    return
            except (OSError, EOFError, ValueError, http.client.HTTPException):
                pass
            if self.stop.is_set():
                return
            self.state = 'retry'
            self.stop.wait(2)

    def pump(self):
        if self.stop.is_set():
            return
        for _ in range(4):
            try:
                data = self.blocks.get_nowait()
            except queue.Empty:
                return
            if not self.device:
                spec = Spec(freq=48000, format=0x8010, channels=2, samples=1024)
                if self.init(0x10) == 0:
                    self.device = self.open(None, 0, C.byref(spec), None, 0)
                if not self.device:
                    self.state = 'device'
                    self.stop.set()
                    return
            if self.size(self.device) >= BLOCK * 5:
                self.clear(self.device)
                self.drops += 5
            if self.send(self.device, data, len(data)):
                self.state = 'device'
                self.stop.set()
                return
            if self.count == 0:
                self.pause(self.device, 0)
            self.count += 1
            self.state = 'playing'

    def close(self):
        self.stop.set()
        if self.device:
            self.shutdown(self.device)
            self.device = 0
        if self.worker:
            self.worker.join(3.5)
