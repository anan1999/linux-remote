"""Resolve native host libraries without assuming Windows DLL names."""
import ctypes.util
from pathlib import Path
import sys


def library_paths(directory):
    directory=Path(directory)
    if sys.platform=='win32':
        names=('SDL2.dll','turbojpeg.dll')
        paths=tuple(str(directory/name) for name in names)
        if not all(Path(path).is_file() for path in paths):
            raise RuntimeError('SDL2.dll and turbojpeg.dll must be beside the application')
        return paths
    if not sys.platform.startswith('linux'):
        raise RuntimeError('Supported host systems: Windows and Linux')
    paths=[]
    directories=[directory]
    if getattr(sys,'frozen',False):directories.append(Path(sys._MEIPASS))
    for name,filename in (('SDL2-2.0','libSDL2-2.0.so.0'),('turbojpeg','libturbojpeg.so.0')):
        bundled=next((folder/filename for folder in directories if (folder/filename).is_file()),None)
        path=str(bundled) if bundled else ctypes.util.find_library(name)
        if not path:raise RuntimeError('Missing '+filename+'; install the Linux Remote Ubuntu package with its dependencies')
        paths.append(path)
    return tuple(paths)
