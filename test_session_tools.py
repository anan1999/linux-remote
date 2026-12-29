import json
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

from session_tools import Recording, export_report, health
from device_support import validate_probe
from test_device_support import capabilities


class SessionTests(unittest.TestCase):
    def test_headless_diagnostics_never_open_tk(self):
        import launch
        with patch.object(launch.sys,'platform','linux'), patch.object(launch.sys,'frozen',True,create=True), patch.dict(launch.os.environ,{},clear=True):
            self.assertFalse(launch.dialog_available())

    def test_static_desktop_and_dead_transport(self):
        state = dict(paused=False, remote_error='', last_packet=99)
        self.assertEqual(health(100,state,1,None),'ready')
        self.assertEqual(health(100,state,None,None),'starting')
        self.assertEqual(health(104,state,1,None),'offline')

    def test_packets_cannot_hide_failed_display(self):
        state = dict(paused=False, remote_error='', last_packet=100)
        self.assertEqual(health(100,state,90,95),'stalled')
        state['decode_error']='bad JPEG'
        self.assertEqual(health(100,state,90,None),'decode')
        state['remote_error']='layer'
        self.assertEqual(health(100,state,90,None),'capture')

    def test_report_drops_free_text_and_device_identifiers(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder)/'report.zip'
            export_report(path,dict(health='secret',serial='secret',last_error='secret',
                                    remote_temperature='secret',rendered_fps=29.9))
            with zipfile.ZipFile(path) as archive:
                self.assertEqual(archive.namelist(),['report.json'])
                raw=archive.read('report.json')
                self.assertNotIn(b'secret',raw)
                self.assertEqual(json.loads(raw)['metrics'],{'rendered_fps':29.9})

    def test_mkv_preserves_jpeg_and_timestamps(self):
        with tempfile.TemporaryDirectory() as folder, patch('session_tools.time.monotonic',side_effect=[1,1,3]):
            path=Path(folder)/'clip.mkv'
            video=Recording(path,(32,32))
            try:
                video.frame(b'jpeg1',(32,32))
                video.frame(b'jpeg2',(32,32))
                self.assertEqual(video.last,2000)
                with self.assertRaises(ValueError):video.frame(b'x',(64,32))
            finally:video.close()
            self.assertIn(b'jpeg2',path.read_bytes())

    def test_unprivileged_requires_drm_but_not_uinput(self):
        self.assertTrue(validate_probe(capabilities(uid=1000)))
        self.assertEqual(validate_probe(capabilities(uid=1000,drm_access=True,uinput=False)),[])

    @unittest.skipUnless(__import__('os').name=='posix','Linux board only')
    def test_view_only_never_opens_input(self):
        from board_server import Remote
        with patch('board_server.CaptureLease'),patch('board_server.NativeCapture'),patch('board_server.Input') as device:
            remote=Remote('token',b'',view_only=True)
            remote.event({'type':'pulse'})
            remote.event({'type':'settings','fps':30})
            with self.assertRaises(ValueError):remote.event({'type':'key','code':30,'down':True})
            device.assert_not_called()
