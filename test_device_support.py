from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
import sys
from unittest.mock import patch,Mock
from device_support import discover,parse_devices,resolve_adb,validate_probe,restore_forward


def capabilities(**changes):
    result=dict(system='Linux',machine='aarch64',uid=0,android_sdk='',weston_pid='123',
        cards=['/dev/dri/card1'],uinput=True,temporary='/tmp',temperature=None,
        release=None,service='inactive',libraries={'libdrm.so.2':True,'libjpeg.so.62':True})
    result.update(changes);return result


class DiscoveryTests(unittest.TestCase):
    def test_usb_reconnect_restores_only_the_same_capture_session(self):
        adb=Mock(side_effect=[SimpleNamespace(returncode=0,stdout='python3 /tmp/session/board_server.py'),
            SimpleNamespace(stdout=''),SimpleNamespace(stdout='')])
        self.assertTrue(restore_forward(adb,'board',12345,23456,20,'/tmp/session'))
        self.assertEqual(adb.call_args.args,('-s','board','forward','--no-rebind','tcp:12345','tcp:23456'))

    def test_reconnect_does_not_replace_another_boards_tunnel(self):
        adb=Mock(side_effect=[SimpleNamespace(returncode=0,stdout='/tmp/session/board_server.py'),
            SimpleNamespace(stdout='other-board tcp:12345 tcp:9999')])
        with self.assertRaisesRegex(RuntimeError,'another session'):
            restore_forward(adb,'board',12345,23456,20,'/tmp/session')
        self.assertEqual(adb.call_count,2)

    def test_rebooted_board_never_gets_an_old_session_forward(self):
        adb=Mock(return_value=SimpleNamespace(returncode=1,stdout=''))
        with self.assertRaisesRegex(RuntimeError,'capture stopped'):
            restore_forward(adb,'board',12345,23456,20,'/tmp/session')
        self.assertEqual(adb.call_count,1)

    def test_custom_app_without_sysclaw_is_accepted(self):
        self.assertEqual(validate_probe(capabilities()),[])

    def test_custom_drm_app_without_weston_is_not_blocked_by_name(self):
        self.assertEqual(validate_probe(capabilities(weston_pid='')),[])

    def test_new_serial_and_android_filter(self):
        def probe(_,serial):return capabilities(android_sdk='35' if serial=='phone' else '')
        adb=lambda *args,**kw:SimpleNamespace(stdout='List of devices attached\nnew-board device product:linux\nphone device\n')
        with patch('device_support.probe_device',side_effect=probe):
            serial,info=discover(adb)
        self.assertEqual(serial,'new-board');self.assertIsNone(info['release'])

    def test_multiple_boards_never_choose_arbitrarily(self):
        adb=lambda *args,**kw:SimpleNamespace(stdout='List of devices attached\none device\ntwo device\n')
        with patch('device_support.probe_device',return_value=capabilities()):
            with self.assertRaisesRegex(RuntimeError,'Multiple compatible'):discover(adb)
            self.assertEqual(discover(adb,choose=lambda devices:'two')[0],'two')

    def test_explicit_serial_does_not_fall_back(self):
        adb=lambda *args,**kw:SimpleNamespace(stdout='List of devices attached\nother device\n')
        with self.assertRaisesRegex(RuntimeError,'not connected'):discover(adb,'missing')

    def test_unauthorized_is_reported_without_probe(self):
        adb=lambda *args,**kw:SimpleNamespace(stdout='List of devices attached\nboard unauthorized\n')
        with patch('device_support.probe_device') as probe:
            with self.assertRaisesRegex(RuntimeError,'unauthorized'):discover(adb)
            probe.assert_not_called()

    def test_wrong_cpu_is_rejected(self):
        self.assertTrue(any('AArch64' in reason for reason in validate_probe(capabilities(machine='x86_64'))))

    def test_bundled_adb_does_not_require_personal_path(self):
        with tempfile.TemporaryDirectory() as directory:
            path=Path(directory)/('adb.exe' if sys.platform=='win32' else 'adb');path.write_bytes(b'test')
            self.assertEqual(Path(resolve_adb(directory,environment={})),path)


if __name__=='__main__':unittest.main()
