"""Length-framed JPEG stream. Limits reject corrupt or unbounded allocations."""
import struct

HEADER = struct.Struct('!IQQQ')
MAX_FRAME = 16 * 1024 * 1024


class ReconnectDelay:
    def __init__(self):self.failures=0
    def reset(self):self.failures=0
    def failed(self):
        delay=min(4,.5*2**min(self.failures,3));self.failures+=1
        return delay


def read_exact(stream, size):
    chunks = bytearray()
    while len(chunks) < size:
        data = stream.read(size-len(chunks))
        if not data:
            raise EOFError('Remote video stream closed')
        chunks.extend(data)
    return bytes(chunks)


def read_frame(stream, codec="jpeg"):
    if codec not in ("jpeg","h264"):raise ValueError("Unsupported video codec")
    size, sequence, captured_ns, encode_ns = HEADER.unpack(read_exact(stream, HEADER.size))
    if size==0:
        return None,{'sequence':sequence,'captured_ns':captured_ns,'encode_ms':0,'heartbeat':True}
    if not 4 <= size <= MAX_FRAME:
        raise ValueError('Invalid video frame length')
    data = read_exact(stream, size)
    if codec=='h264':
        if not data.startswith((b'\x00\x00\x01',b'\x00\x00\x00\x01')):raise ValueError('Invalid H.264 access unit')
    elif not data.startswith(b'\xff\xd8') or not data.endswith(b'\xff\xd9'):
        raise ValueError('Invalid JPEG frame')
    return data, {'sequence':sequence,'captured_ns':captured_ns,'encode_ms':encode_ns/1e6}
