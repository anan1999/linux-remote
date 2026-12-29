from pathlib import Path
import tempfile
import unittest
import zipfile
from repair_package import repair


class PackageTests(unittest.TestCase):
    def test_windows_zip_update_restores_linux_execution_without_reverting_payload(self):
        with tempfile.TemporaryDirectory() as directory:
            source=Path(directory)/'bad.zip';destination=Path(directory)/'fixed.zip'
            names=('LinuxRemote/LinuxRemote-Ubuntu-x64','LinuxRemote/_ubuntu/adb','LinuxRemote/_ubuntu/libaix_capture.so')
            with zipfile.ZipFile(source,'w') as archive:
                for name in names:
                    item=zipfile.ZipInfo(name);item.create_system=0
                    item.external_attr=0o100755<<16
                    archive.writestr(item,b'user-updated-payload:'+name.encode())
            repair(source,destination)
            with zipfile.ZipFile(source) as before,zipfile.ZipFile(destination) as after:
                for name in names:
                    self.assertEqual(before.read(name),after.read(name))
                    self.assertEqual(after.getinfo(name).create_system,3)
                for name in names[:2]:self.assertEqual((after.getinfo(name).external_attr>>16)&0o777,0o755)


if __name__=='__main__':unittest.main()
