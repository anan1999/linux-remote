"""Session-owned input and media workers. Neither depends on SDL or Tk."""
from collections import deque
from pathlib import Path
import queue
import threading
import time

from session_tools import Recording


class InputMailbox:
    """Keep key/button order, coalesce pointer motion and prioritize release."""
    def __init__(self, capacity=256):
        self.capacity = capacity
        self.pending = deque()
        self.cv = threading.Condition()
        self.closed = False

    @staticmethod
    def motion(event):
        return event.get('type') == 'pointer' and 'button' not in event

    def put(self, event):
        with self.cv:
            if self.closed:
                return False
            if event['type'] == 'release':
                self.pending.clear()
            elif self.pending and self.motion(self.pending[-1]) and self.motion(event):
                self.pending[-1] = event
                return True
            ok = len(self.pending) < self.capacity
            if not ok:
                self.pending.clear()
                event = {'type': 'release'}
            self.pending.append(event)
            self.cv.notify()
            return ok

    def get(self):
        with self.cv:
            self.cv.wait_for(lambda: self.pending or self.closed)
            return self.pending.popleft() if self.pending else None

    def close(self):
        with self.cv:
            self.closed = True
            self.pending.clear()
            self.cv.notify_all()


class MediaWriter:
    """One producer (viewer) and one file owner. Never block presentation on disk."""
    def __init__(self, folder=None, factory=Recording, capacity=8):
        self.folder = Path(folder) if folder else Path.home() / 'LinuxRemote'
        self.factory = factory
        self.capacity = capacity
        self.jobs = queue.Queue(maxsize=capacity+2)
        self.messages = queue.SimpleQueue()
        self.active = None
        self.dropped = 0
        self.thread = threading.Thread(target=self._run, daemon=True, name='media-writer')
        self.thread.start()

    def action(self, record, jpeg, size):
        if record and self.active:
            self._stop(jpeg, size)
            return
        if not jpeg:
            self.messages.put((None, '請等待 JPEG 畫面'))
            return
        if self.jobs.qsize() >= self.capacity:
            self.messages.put((None, '磁碟忙碌，請稍後再試'))
            return
        stamp = time.strftime('%Y%m%d-%H%M%S-') + str(time.time_ns())
        path = self.folder / (stamp + ('.mkv' if record else '.jpg'))
        if record:
            self.active = path
        self.jobs.put_nowait(('start' if record else 'shot', path, jpeg, size, time.monotonic()))

    def frame(self, jpeg, size):
        if not self.active:
            return
        if self.jobs.qsize() >= self.capacity:
            self.dropped += 1
            return
        self.jobs.put_nowait(('frame', self.active, jpeg, size, time.monotonic()))

    def _stop(self, jpeg, size):
        # Two reserved slots guarantee room for stop and shutdown even on a full disk queue.
        self.jobs.put_nowait(('stop', self.active, jpeg, size, time.monotonic()))
        self.active = None

    def poll(self):
        try:
            failed, message = self.messages.get_nowait()
        except queue.Empty:
            return None
        if failed and failed == self.active:
            self.active = None
        return message

    def close(self, jpeg, size):
        if self.active:
            self._stop(jpeg, size)
        self.jobs.put_nowait(None)
        self.thread.join(4)
        return not self.thread.is_alive()

    def _run(self):
        movie = current = None
        for job in iter(self.jobs.get, None):
            kind, path, jpeg, size, stamp = job
            try:
                if kind in ('start', 'shot'):
                    self.folder.mkdir(exist_ok=True, parents=True)
                if kind == 'shot':
                    with path.open('xb') as file:
                        file.write(jpeg)
                    self.messages.put((None, '截圖已存入 ~/LinuxRemote'))
                    continue
                if kind == 'start':
                    movie = self.factory(path, size, started=stamp)
                    current = path
                if path != current or movie is None:
                    continue
                if jpeg:
                    movie.frame(jpeg, size, stamp)
                if kind == 'stop':
                    movie.close()
                    movie = current = None
                    self.messages.put((None, '錄影已儲存'))
            except (OSError, ValueError) as exc:
                if kind != 'shot' and current == path and movie:
                    try:
                        movie.close()
                    except OSError:
                        pass
                    movie = current = None
                self.messages.put((path, str(exc)))
