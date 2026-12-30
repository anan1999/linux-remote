import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch
from pathlib import Path
from android_backend import command, displays, run_android
from device_support import probe_device, validate_probe, discover
from test_device_support import capabilities


class AndroidTests(unittest.TestCase):
    def test_probe_avoids_linux_commands(self):
        adb=Mock(return_value=SimpleNamespace(stdout='33\n'))
        info=probe_device(adb,'phone')
        self.assertEqual(info['system'],'Android')
        self.assertFalse(validate_probe(info))
        adb.assert_called_once_with('-s','phone','shell','getprop ro.build.version.sdk',check=False)

    def test_mixed_devices_never_pick_one_implicitly(self):
        adb=Mock(return_value=SimpleNamespace(stdout='phone device\nboard device\n'))
        with patch('device_support.probe_device',side_effect=lambda a,s: capabilities() if s=='board' else dict(system='Android',android_sdk='33')):
            with self.assertRaisesRegex(RuntimeError,'Multiple'):discover(adb)
            self.assertEqual(discover(adb,'board')[1]['system'],'Linux')
            self.assertEqual(discover(adb,'phone')[1]['system'],'Android')

    def test_display_numbers_are_not_list_indices(self):
        text='DisplayInfo{"HDMI", displayId 7", real 1920 x 1080, state ON}\nDisplayInfo{"Internal", displayId 0, real 800 x 600}'
        self.assertEqual([d['display_id'] for d in displays(text+'\n'+text)], [0,7])
        self.assertEqual(displays('Permission denied')[0]['display_id'],0)

    def test_arguments(self):
        args=SimpleNamespace(serial='phone',display_id=7,fps=60,max_size=0,view_only=True,duration=3)
        cmd=command('scrcpy',args)
        for flag in ['--serial=phone','--display-id=7','--max-fps=60','--no-control','--time-limit=3']:
            self.assertIn(flag,cmd)
        self.assertFalse(any(x.startswith('--max-size') for x in cmd))
        args.max_size=1280
        self.assertIn('--max-size=1280',command('scrcpy',args))

    def test_switch_stops_only_child(self):
        args=SimpleNamespace(serial='phone',display_id=0,connector='Display 0',fps=30,max_size=0,view_only=False,duration=0)
        ui=Mock()
        ui.poll.return_value=(('reconnect',{'serial':'board'}),None)
        with patch('android_backend.executable',return_value=Path('scrcpy')),patch('android_backend.subprocess.Popen') as start:
            child=start.return_value
            child.poll.return_value=None
            result=run_android(args,'adb',Path('.'),ui)
            self.assertEqual(result[0],'reconnect')
            child.terminate.assert_called_once()
            child.wait.assert_called_once_with(timeout=3)
