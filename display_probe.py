"""Executed over ADB with python3 -c; reads connected DRM outputs without changing them."""
import ctypes as C
import glob
import json
import os

U=C.c_uint32;P=C.POINTER(U)
class Resources(C.Structure):
    _fields_=[('nf',C.c_int),('f',P),('nc',C.c_int),('c',P),('no',C.c_int),('o',P),
              ('ne',C.c_int),('e',P),('minw',U),('maxw',U),('minh',U),('maxh',U)]
class Connector(C.Structure):
    _fields_=[('id',U),('encoder',U),('type',U),('type_id',U),('connection',C.c_int),
              ('mmw',U),('mmh',U),('subpixel',C.c_int),('nm',C.c_int),('modes',C.c_void_p),
              ('np',C.c_int),('props',P),('values',C.c_void_p),('ne',C.c_int),('encoders',P)]
class Encoder(C.Structure):
    _fields_=[('id',U),('type',U),('crtc',U),('possible',U),('clones',U)]
class Crtc(C.Structure):
    _fields_=[('id',U),('fb',U),('x',U),('y',U),('w',U),('h',U),('valid',C.c_int)]


def outputs():
    lib=C.CDLL('libdrm.so.2')
    for name,structure in (('Resources',Resources),('Connector',Connector),('Encoder',Encoder),('Crtc',Crtc)):
        function=getattr(lib,'drmModeGet'+name);function.restype=C.POINTER(structure)
        function.argtypes=[C.c_int] if name=='Resources' else [C.c_int,U]
        getattr(lib,'drmModeFree'+name).argtypes=[C.c_void_p]
    names={1:'VGA',7:'LVDS',10:'DP',11:'HDMI-A',12:'HDMI-B',14:'eDP',15:'Virtual',16:'DSI',17:'DPI'}
    result=[]
    for path in sorted(glob.glob('/dev/dri/card[0-9]*')):
        try:fd=os.open(path,os.O_RDWR|os.O_CLOEXEC)
        except OSError:continue
        resources=None
        try:
            resources=lib.drmModeGetResources(fd)
            if not resources:continue
            for index in range(resources.contents.no):
                connector=lib.drmModeGetConnector(fd,resources.contents.o[index])
                if not connector:continue
                encoder=crtc=None
                try:
                    c=connector.contents
                    if c.connection!=1 or not c.encoder:continue
                    encoder=lib.drmModeGetEncoder(fd,c.encoder)
                    if not encoder or not encoder.contents.crtc:continue
                    crtc=lib.drmModeGetCrtc(fd,encoder.contents.crtc)
                    if not crtc or not crtc.contents.valid:continue
                    result.append(dict(card=path,connector=names.get(c.type,'Unknown')+'-'+str(c.type_id),
                        width=crtc.contents.w,height=crtc.contents.h))
                finally:
                    if crtc:lib.drmModeFreeCrtc(crtc)
                    if encoder:lib.drmModeFreeEncoder(encoder)
                    lib.drmModeFreeConnector(connector)
        finally:
            if resources:lib.drmModeFreeResources(resources)
            os.close(fd)
    return result


if __name__=='__main__':print(json.dumps(outputs()))
