"""Read-only DRM scanout -> SIMD JPEG; no display master or modesetting."""
import ctypes as C
import glob
from pathlib import Path

APP_VERSION='0.5.0'


class CapturePacer:
    """Limit capture CPU duty to ~55% of one core, separate from AP workload."""
    def __init__(self):self.cpu=self.wall=0.0

    def observe(self,cpu,wall):
        self.cpu=cpu if not self.cpu else .8*self.cpu+.2*cpu
        self.wall=wall if not self.wall else .8*self.wall+.2*wall

    def interval(self,fps,temperature=None,idle_seconds=0):
        limit=min(fps,8 if temperature is not None and temperature>=80000 else
            15 if temperature is not None and temperature>=75000 else fps)
        if idle_seconds>=2:limit=min(limit,5)
        return max(1/limit,self.cpu/.55,self.wall/.85)


class NativeCapture:
    def __init__(self, quality=85, card=None, connector=None,max_size=1280):
        self.lib = C.CDLL(str(Path(__file__).with_name('libaix_capture.so')))
        self.lib.aix_capture_open.restype = C.c_void_p
        self.lib.aix_capture_open.argtypes = [C.c_char_p,C.c_char_p]
        self.lib.aix_capture_close.argtypes = [C.c_void_p]
        self.lib.aix_capture_error.argtypes = [C.c_void_p]
        self.lib.aix_capture_error.restype = C.c_char_p
        self.lib.aix_capture_free.argtypes = [C.c_void_p]
        self.lib.aix_capture_set_max_size.argtypes=[C.c_void_p,C.c_uint32]
        self.lib.aix_capture_frame.argtypes = [C.c_void_p, C.c_int, C.POINTER(C.c_void_p),
            C.POINTER(C.c_ulong), C.POINTER(C.c_uint32), C.POINTER(C.c_uint32)]
        self.quality = quality
        self.width = self.height = 0
        self.context=None
        candidates=[card] if card else sorted(glob.glob('/dev/dri/card[0-9]*'))
        errors=[];valid=[]
        for candidate in candidates:
            context=self.lib.aix_capture_open(candidate.encode(),(connector or '').encode())
            error=self.lib.aix_capture_error(context)
            if error:
                errors.append(candidate+': '+error.decode())
                if context:self.lib.aix_capture_close(context)
            elif context:valid.append((candidate,context))
        if len(valid)!=1:
            for _,context in valid:self.lib.aix_capture_close(context)
            if len(valid)>1:raise RuntimeError('Multiple active DRM cards; set --drm-card: '+', '.join(p for p,_ in valid))
            raise RuntimeError('No capture output. '+'; '.join(errors))
        self.card,self.context=valid[0]
        self.lib.aix_capture_set_max_size(self.context,max_size)

    def frame(self):
        pointer, size, w, h = C.c_void_p(), C.c_ulong(), C.c_uint32(), C.c_uint32()
        result=self.lib.aix_capture_frame(self.context, self.quality, C.byref(pointer),
                C.byref(size), C.byref(w), C.byref(h))
        if result==1:return None
        if result:
            raise RuntimeError(self.lib.aix_capture_error(self.context).decode())
        try:
            self.width, self.height = w.value, h.value
            return C.string_at(pointer, size.value)
        finally:
            self.lib.aix_capture_free(pointer)

    def close(self):
        if self.context:
            self.lib.aix_capture_close(self.context)
            self.context = None
