"""Direct SIMD JPEG decoding into caller-owned buffers; no Python pixel packing."""
import ctypes as C


class NativeJPEG:
    def __init__(self, path):
        self.lib=C.CDLL(str(path))
        self.lib.tjInitDecompress.restype=C.c_void_p
        self.lib.tjDecompressHeader3.argtypes=[C.c_void_p,C.c_char_p,C.c_ulong,
            C.POINTER(C.c_int),C.POINTER(C.c_int),C.POINTER(C.c_int),C.POINTER(C.c_int)]
        self.lib.tjDecompress2.argtypes=[C.c_void_p,C.c_char_p,C.c_ulong,C.c_void_p,
            C.c_int,C.c_int,C.c_int,C.c_int,C.c_int]
        self.lib.tjGetErrorStr2.argtypes=[C.c_void_p];self.lib.tjGetErrorStr2.restype=C.c_char_p
        self.lib.tjDestroy.argtypes=[C.c_void_p]
        self.handle=self.lib.tjInitDecompress()
        if not self.handle:raise RuntimeError('TurboJPEG initialization failed')

    def dimensions(self, data):
        w,h,subsample,colorspace=(C.c_int() for _ in range(4))
        if self.lib.tjDecompressHeader3(self.handle,data,len(data),C.byref(w),C.byref(h),
                C.byref(subsample),C.byref(colorspace)):
            raise ValueError(self.lib.tjGetErrorStr2(self.handle).decode())
        if not 0<w.value<=8192 or not 0<h.value<=8192 or w.value*h.value>16*1024*1024:
            raise ValueError('Invalid JPEG dimensions')
        return w.value,h.value

    def decode(self, data, target, size):
        w,h=size
        if len(target)<w*h*4:raise ValueError('JPEG destination buffer too small')
        if self.lib.tjDecompress2(self.handle,data,len(data),target,w,w*4,h,3,2048|256):
            raise ValueError(self.lib.tjGetErrorStr2(self.handle).decode())

    def close(self):
        if self.handle:self.lib.tjDestroy(self.handle);self.handle=None
