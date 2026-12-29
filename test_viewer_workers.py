import tempfile
import threading
import unittest
from pathlib import Path

from viewer_workers import InputMailbox, MediaWriter


class WorkerTests(unittest.TestCase):
    def test_motion_coalesced_without_crossing_a_click(self):
        box = InputMailbox()
        for x in range(500):
            box.put(dict(type='pointer', x=x))
        box.put(dict(type='pointer', button=1))
        box.put(dict(type='pointer', x=500))
        self.assertEqual(box.get()['x'], 499)
        self.assertEqual(box.get()['button'], 1)
        self.assertEqual(box.get()['x'], 500)

    def test_release_discards_stale_input(self):
        box = InputMailbox(1)
        box.put(dict(type='key'))
        self.assertFalse(box.put(dict(type='key')))
        self.assertEqual(box.get(), dict(type='release'))
        box.put(dict(type='key'))
        self.assertTrue(box.put(dict(type='release')))
        self.assertEqual(box.get(), dict(type='release'))

    def test_idle_sender_wakes_for_shutdown(self):
        box = InputMailbox()
        events = []
        worker = threading.Thread(target=lambda: events.append(box.get()), daemon=True)
        worker.start()
        box.close()
        worker.join(1)
        self.assertEqual(events, [None])

    def test_blocked_disk_cannot_fill_stop_slots(self):
        entered, resume, closed = threading.Event(), threading.Event(), threading.Event()
        stamps = []

        class SlowDisk:
            def __init__(self, path, size, started):
                entered.set()
                resume.wait(3)

            def frame(self, jpeg, size, stamp):
                stamps.append(stamp)

            def close(self):
                closed.set()

        with tempfile.TemporaryDirectory() as folder:
            writer = MediaWriter(folder, SlowDisk, capacity=2)
            writer.action(True, b'jpeg', (1,1))
            self.assertTrue(entered.wait(1))
            for _ in range(100):
                writer.frame(b'jpeg', (1,1))
            self.assertEqual(writer.dropped, 98)
            writer.action(True, b'jpeg', (1,1))
            resume.set()
            self.assertTrue(writer.close(None, (1,1)))
            self.assertTrue(closed.is_set())
            self.assertEqual(len(stamps), 4)
            self.assertEqual(stamps, sorted(stamps))

    def test_snapshot_and_resolution_change(self):
        with tempfile.TemporaryDirectory() as folder:
            writer = MediaWriter(folder)
            writer.action(False, b'original', (2,2))
            writer.action(True, b'first', (2,2))
            writer.frame(b'second', (4,4))
            self.assertTrue(writer.close(None, (4,4)))
            self.assertEqual(next(Path(folder).glob('*.jpg')).read_bytes(), b'original')
            self.assertIn('截圖', writer.poll())
            self.assertIn('解析度', writer.poll())

    def test_failed_open_preserves_worker(self):
        def full(*args, **kwargs):
            raise OSError('disk full')

        with tempfile.TemporaryDirectory() as folder:
            writer = MediaWriter(folder, full)
            writer.action(True, b'first', (2,2))
            writer.action(False, b'snapshot', (2,2))
            self.assertTrue(writer.close(None, (2,2)))
            self.assertEqual(writer.poll(), 'disk full')
            self.assertEqual(next(Path(folder).glob('*.jpg')).read_bytes(), b'snapshot')
