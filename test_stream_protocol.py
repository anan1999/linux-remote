import io
import unittest
from stream_protocol import HEADER, MAX_FRAME, read_frame,ReconnectDelay


class Fragmented:
    def __init__(self, data):
        self.stream = io.BytesIO(data)
    def read(self, size):
        return self.stream.read(min(size, 3))


class StreamTests(unittest.TestCase):
    def test_idle_heartbeat_does_not_consume_next_frame(self):
        jpeg=b'\xff\xd8abc\xff\xd9'
        stream=Fragmented(HEADER.pack(0,7,100,0)+HEADER.pack(len(jpeg),8,101,12)+jpeg)
        self.assertIsNone(read_frame(stream)[0])
        self.assertEqual(read_frame(stream)[0],jpeg)

    def test_reconnect_backoff_is_bounded_and_recovers(self):
        delay=ReconnectDelay()
        self.assertEqual([delay.failed() for _ in range(6)],[.5,1,2,4,4,4])
        delay.reset();self.assertEqual(delay.failed(),.5)

    def test_fragmented_back_to_back_frames(self):
        jpeg = b'\xff\xd8abcdef\xff\xd9'
        data = b''.join(HEADER.pack(len(jpeg), seq, 1000, 2000000)+jpeg for seq in (1,3))
        stream = Fragmented(data)
        self.assertEqual(read_frame(stream), (jpeg, {'sequence':1,'captured_ns':1000,'encode_ms':2.0}))
        self.assertEqual(read_frame(stream)[1]['sequence'], 3)
        with self.assertRaises(EOFError): read_frame(stream)

    def test_truncated_payload(self):
        with self.assertRaises(EOFError):
            read_frame(io.BytesIO(HEADER.pack(10,1,1,1)+b'123'))

    def test_unbounded_length_rejected_before_payload(self):
        with self.assertRaises(ValueError):
            read_frame(io.BytesIO(HEADER.pack(MAX_FRAME+1,1,1,1)))

    def test_corrupt_jpeg(self):
        with self.assertRaises(ValueError):
            read_frame(io.BytesIO(HEADER.pack(4,1,1,1)+b'bad!'))


if __name__ == '__main__': unittest.main()
