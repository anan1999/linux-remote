import io
import os
import threading
import time
import unittest
import urllib.request
from types import SimpleNamespace
from unittest.mock import Mock, patch

from android_backend import command
from playback_audio import Playback, BLOCK


class PlaybackTests(unittest.TestCase):
    def test_android_forward_output_only(self):
        args = SimpleNamespace(serial='device',fps=30,max_size=0,duration=0,view_only=True,audio=True)
        self.assertIn('--audio-source=output',command('scrcpy',args))
        args.audio=False
        self.assertIn('--no-audio',command('scrcpy',args))
        self.assertNotIn('--audio-source=output',command('scrcpy',args))

    def test_disabled_never_opens_output(self):
        api=Mock()
        player=Playback(api,None)
        player.close()
        api.assert_not_called()

    def test_slow_consumer_and_unavailable_device(self):
        stream=io.BytesIO(bytes(BLOCK*30))
        stream.headers={'Content-Type':'application/x-pcm-s16le'}
        player=Playback(lambda *args:lambda *args:0, lambda:stream)
        try:
            for _ in range(100):
                if stream.closed:break
                time.sleep(.01)
            self.assertEqual(player.blocks.qsize(),4)
            self.assertEqual(player.drops,26)
            player.pump()
            self.assertEqual(player.state,'device')
        finally:
            player.close()

    @unittest.skipUnless(os.name=='posix','Linux board only')
    def test_never_falls_back_to_default_source(self):
        import board_server
        with patch('board_server.shutil.which',return_value='ok'),patch('pathlib.Path.is_socket',return_value=True),patch('subprocess.check_output') as check:
            check.side_effect=lambda cmd,**kw:'Default Sink: hdmi' if cmd[-1]=='info' else '0 alsa_input.mic'
            self.assertIsNone(board_server.monitor_command())
            check.side_effect=lambda cmd,**kw:'Default Sink: hdmi' if cmd[-1]=='info' else '1 hdmi.monitor'
            self.assertIn('--device=hdmi.monitor',board_server.monitor_command()[0])

    @unittest.skipUnless(os.name=='posix','Linux board only')
    def test_audio_endpoint_requires_token_and_consent(self):
        from http.server import ThreadingHTTPServer
        from board_server import handler
        remote=SimpleNamespace(token='test',audio_enabled=False,audio_lock=threading.Lock())
        server=ThreadingHTTPServer(('127.0.0.1',0),handler(remote))
        worker=threading.Thread(target=server.serve_forever,daemon=True)
        worker.start()
        try:
            with patch('board_server.monitor_command',return_value=None) as monitor:
                for token,enabled,code in [('wrong',True,401),('test',False,403),('test',True,503)]:
                    remote.audio_enabled=enabled
                    request=urllib.request.Request('http://127.0.0.1:%d/audio'%server.server_port,
                        headers={'Authorization':'Bearer '+token})
                    with self.assertRaises(urllib.error.HTTPError) as err:
                        urllib.request.urlopen(request,timeout=2)
                    self.assertEqual(err.exception.code,code)
                    err.exception.close()
                monitor.assert_called_once()
        finally:
            server.shutdown()
            server.server_close()
            worker.join(2)
