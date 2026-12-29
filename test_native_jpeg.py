import ctypes as C
import io
from pathlib import Path
import unittest
import os
import sys
from host_runtime import library_paths
from PIL import Image, ImageChops, ImageStat
from native_jpeg import NativeJPEG

DLL=Path(__file__).resolve().parent/'outputs/jpeg-runtime/bin/turbojpeg.dll'
if not DLL.exists():DLL=Path(__file__).parent/'runtime/turbojpeg.dll'
if sys.platform.startswith('linux'):
    try:DLL=library_paths(os.environ.get('AIX_REMOTE_RUNTIME_DIR',Path(__file__).parent))[1]
    except RuntimeError:DLL=None


@unittest.skipUnless(DLL and (isinstance(DLL,str) or DLL.exists()),'TurboJPEG runtime unavailable')
class NativeJPEGTests(unittest.TestCase):
    def setUp(self):
        self.decoder=NativeJPEG(DLL)
        image=Image.new('RGB',(64,48),(20,150,200))
        stream=io.BytesIO();image.save(stream,format='JPEG',quality=90,subsampling=0)
        self.data=stream.getvalue()
    def tearDown(self):self.decoder.close()

    def test_bgrx_pixels_and_geometry(self):
        size=self.decoder.dimensions(self.data)
        self.assertEqual(size,(64,48))
        pixels=C.create_string_buffer(64*48*4)
        self.decoder.decode(self.data,pixels,size)
        actual=Image.frombytes('RGB',size,bytes(pixels),'raw','BGRX')
        expected=Image.open(io.BytesIO(self.data)).convert('RGB')
        self.assertLess(max(ImageStat.Stat(ImageChops.difference(actual,expected)).mean),3)

    def test_output_bounds_before_native_write(self):
        with self.assertRaises(ValueError):
            self.decoder.decode(self.data,C.create_string_buffer(4),(64,48))

    def test_corrupt_header(self):
        with self.assertRaises(ValueError):self.decoder.dimensions(b'not a jpeg')


if __name__=='__main__':unittest.main()
