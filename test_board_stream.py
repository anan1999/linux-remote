import os
import threading
import time
import unittest
import urllib.request
import tempfile
from types import SimpleNamespace
from unittest.mock import Mock,patch


@unittest.skipUnless(os.name=='posix','Board HTTP tests run on Linux')
class BoardStreamTests(unittest.TestCase):
    def test_compositor_death_and_pid_reuse_are_latched(self):
        from board_server import ProcessWatch,Remote
        with tempfile.TemporaryDirectory() as directory:
            proc=__import__('pathlib').Path(directory);(proc/'12').mkdir()
            stat=proc/'12'/'stat'
            def write(start,state='S'):
                stat.write_text('12 (name with spaces) '+state+' '+' '.join(['0']*18+[str(start)]))
            write(123)
            watch=ProcessWatch(12,proc);self.assertTrue(watch.alive())
            write(124);self.assertFalse(watch.alive())
            write(123);self.assertFalse(watch.alive())
            remote=Remote.__new__(Remote);remote.desktop_watch=watch
            self.assertIn('compositor exited',remote.current_error)
            remote.lock=threading.Lock();remote.input=Mock()
            with self.assertRaisesRegex(ValueError,'compositor exited'):
                remote.event({'type':'key','code':30,'down':True})
            remote.input.key.assert_not_called();remote.input.release.assert_called_once()
            write(123,'Z');self.assertFalse(ProcessWatch(12,proc).alive())
            stat.unlink();self.assertFalse(ProcessWatch(12,proc).alive())

    def test_capture_stops_after_real_watched_process_exits(self):
        import subprocess,sys
        from board_server import Remote
        child=subprocess.Popen([sys.executable,'-c','import time;time.sleep(30)'])
        try:
            with patch('board_server.CaptureLease'),patch('board_server.NativeCapture') as backend,patch('board_server.Input'):
                backend.return_value.frame.return_value=None
                remote=Remote('token',b'',watch_pid=child.pid)
                remote.input.last=time.monotonic();remote.video_until=time.monotonic()+10
                remote.worker.start()
                deadline=time.monotonic()+2
                while not remote.capture_attempts and time.monotonic()<deadline:time.sleep(.01)
                self.assertGreater(remote.capture_attempts,0)
                child.terminate();child.wait(2);time.sleep(.1)
                count=remote.capture_attempts;time.sleep(.2)
                self.assertEqual(remote.capture_attempts,count)
                self.assertIn('compositor exited',remote.current_error)
                remote.stop.set();remote.worker.join(2)
        finally:
            if child.poll() is None:child.terminate();child.wait(2)
            if 'remote' in locals():remote.stop.set();remote.worker.join(2)

    def test_only_one_capture_job_can_hold_the_board(self):
        from board_server import CaptureLease
        with tempfile.TemporaryDirectory() as directory:
            path=directory+'/capture.lock';first=CaptureLease(path,timeout=0)
            try:
                with self.assertRaisesRegex(RuntimeError,'Another Linux Remote'):CaptureLease(path,timeout=0)
            finally:first.close()
            CaptureLease(path,timeout=0).close()

    def test_failed_capture_heartbeats_and_dead_clients_do_not_leave_threads(self):
        from http.server import ThreadingHTTPServer
        from board_server import handler
        from stream_protocol import read_frame
        remote=SimpleNamespace(token='test-token',html=b'',stop=threading.Event(),
            clients=time.monotonic(),video_until=0,condition=threading.Condition(),
            sequence=0,packet=None,current_error='unsupported video format')
        server=ThreadingHTTPServer(('127.0.0.1',0),handler(remote))
        worker=threading.Thread(target=server.serve_forever,daemon=True);worker.start()
        baseline=threading.active_count()
        try:
            with patch('board_server.HEARTBEAT_INTERVAL',.05):
                for _ in range(4):
                    request=urllib.request.Request('http://127.0.0.1:'+str(server.server_port)+'/stream',
                        headers={'Authorization':'Bearer test-token'})
                    with urllib.request.urlopen(request,timeout=2) as stream:
                        self.assertIsNone(read_frame(stream)[0])
                deadline=time.monotonic()+2
                while threading.active_count()>baseline and time.monotonic()<deadline:time.sleep(.02)
                self.assertLessEqual(threading.active_count(),baseline)
        finally:
            remote.stop.set();server.shutdown();server.server_close();worker.join(2)

    def test_unchanged_pixels_keep_last_valid_frame_without_a_new_packet(self):
        from board_server import Remote
        remote=Remote.__new__(Remote)
        remote.capture_backend=SimpleNamespace(frame=Mock(return_value=None))
        remote.condition=threading.Condition();remote.capture_attempts=0;remote.unchanged_frames=0
        remote.frame=b'previous-frame';remote.sequence=5;remote.error='temporary error'
        remote.capture()
        self.assertEqual(remote.sequence,5);self.assertEqual(remote.frame,b'previous-frame')
        self.assertEqual(remote.unchanged_frames,1);self.assertEqual(remote.error,'')

    def test_stalled_drm_call_is_reported_instead_of_silent_static_video(self):
        from board_server import Remote
        remote=Remote.__new__(Remote);remote.capture_busy_since=time.monotonic()-4;remote.error=''
        self.assertIn('stalled',remote.current_error)

    def test_watchdog_runs_even_if_capture_is_blocked(self):
        from board_server import Remote
        remote=Remote.__new__(Remote);remote.stop=Mock();remote.stop.is_set.side_effect=[False,True]
        remote.lock=threading.Lock();remote.input=Mock();remote.input.last=time.monotonic()-5
        with patch('board_server.glob.glob',return_value=[]):remote.thermal_loop()
        remote.input.release.assert_called_once()


if __name__=='__main__':unittest.main()
