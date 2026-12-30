"""Host-side health, anonymous counters and timestamped JPEG recording."""
import json
import math
from pathlib import Path
import platform
import struct
import time
import zipfile

from drm_capture import APP_VERSION


def health(now, state, last_present, pending_since):
    if state['paused']:
        return 'paused'
    if state['remote_error']:
        return 'capture'
    if now - state['last_packet'] > 3:
        return 'offline'
    if state.get('decode_error'):
        return 'decode'
    if pending_since is not None and now - pending_since > 2:
        return 'stalled'
    return 'ready' if last_present is not None else 'starting'


LABELS = dict(paused='已最小化', capture='板端擷取暫停', offline='USB 串流中斷，正在重連',
              decode='解碼失敗，等待有效畫面', stalled='畫面未更新，正在重連', starting='正在等待首張畫面')


def export_report(path, metrics):
    keys = ('received_fps decoded_fps rendered_fps remote_temperature remote_cpu_percent '
            'receive_to_present_ms width height video_reconnects input_errors decode_errors audio_blocks audio_drops recording_drops '
            'dropped_before_render dropped_before_decode heartbeats remote_capture_attempts '
            'remote_unchanged_frames').split()
    data = {k: round(metrics[k], 2) for k in keys
            if type(metrics.get(k)) in (float, int) and math.isfinite(metrics[k])}
    status = metrics.get('health')
    report = dict(version=APP_VERSION, host=platform.system(), metrics=data,
                  status=status if status in (*LABELS, 'ready') else 'unknown')
    with zipfile.ZipFile(path, 'w', zipfile.ZIP_DEFLATED) as archive:
        archive.writestr('report.json', json.dumps(report, indent=2))


def element(tag, value):
    if isinstance(value, int):
        value = value.to_bytes(max(1, (value.bit_length()+7)//8), 'big')
    size = len(value)
    n = max(1, ((size+1).bit_length()+6)//7)
    return bytes.fromhex(tag) + ((1 << (7*n)) | size).to_bytes(n, 'big') + value


class Recording:
    """One Matroska cluster per keyframe. Reuse JPEG bytes without re-encoding."""
    def __init__(self, path, size, started=None):
        self.size = size
        self.started = time.monotonic() if started is None else started
        self.last = -1
        header = (element('4286', 1) + element('42f7', 1) + element('42f2', 4)
                  + element('42f3', 8) + element('4282', b'matroska')
                  + element('4287', 4) + element('4285', 2))
        info = element('2ad7b1', 1000000) + element('4d80', b'Linux Remote') + element('5741', b'Linux Remote')
        video = element('b0', size[0]) + element('ba', size[1])
        track = (element('d7', 1) + element('73c5', 1) + element('83', 1)
                 + element('86', b'V_MJPEG') + element('e0', video))
        self.file = Path(path).open('xb')
        try:
            self.file.write(element('1a45dfa3', header) + bytes.fromhex('1853806701ffffffffffffff')
                            + element('1549a966', info) + element('1654ae6b', element('ae', track)))
        except Exception:
            self.close()
            raise

    def frame(self, jpeg, size, stamp=None):
        if size != self.size:
            raise ValueError('解析度改變，已停止錄影')
        stamp = time.monotonic() if stamp is None else stamp
        ms = max(self.last+1, int((stamp-self.started)*1000))
        self.last = ms
        block = struct.pack('>BhB', 129, 0, 128) + jpeg
        self.file.write(element('1f43b675', element('e7', ms) + element('a3', block)))

    def close(self):
        self.file.close()
