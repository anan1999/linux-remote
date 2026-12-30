"""Bundle the verified upstream portable client next to each launcher."""
import hashlib
from pathlib import Path
import tarfile
import zipfile

WINDOWS = 'scrcpy-win64-v3.3.1.zip'
LINUX = 'scrcpy-linux-x86_64-v3.3.1.tar.gz'
DIGESTS = {
    WINDOWS: '4fcad494772a3ae5de9a133149f8856d2fc429b41795f7cf7c754e0c1bb6fbc0',
    LINUX: 'bbfe54c6b178adafeaffbbfbbc1548a74486553170c63e63bdd41863ad123422',
}


def bundle_android(output, stage, modes):
    for name, digest in DIGESTS.items():
        if hashlib.sha256((output/name).read_bytes()).hexdigest() != digest:
            raise ValueError('Unexpected upstream archive: '+name)
    for platform, archive, prefix, files in [
        ('windows', WINDOWS, 'scrcpy-win64-v3.3.1/', ['scrcpy.exe','SDL2.dll','libusb-1.0.dll',
         'avcodec-61.dll','avformat-61.dll','avutil-59.dll','swresample-5.dll']),
        ('ubuntu', LINUX, 'scrcpy-linux-x86_64-v3.3.1/', ['scrcpy','scrcpy.1']),
    ]:
        directory = stage / ('android-'+platform)
        directory.mkdir()
        windows = platform == 'windows'
        with (zipfile.ZipFile(output/archive) if windows else tarfile.open(output/archive)) as source:
            for filename in files+['scrcpy-server','icon.png']:
                member = prefix + filename
                data = source.read(member) if windows else source.extractfile(member).read()
                target = directory / filename
                target.write_bytes(data)
                if filename == 'scrcpy':
                    modes[target.relative_to(stage).as_posix()] = 0o755
        (directory/'LICENSE.txt').write_bytes((output/'LICENSE-scrcpy.txt').read_bytes())
        (directory/'SOURCE.txt').write_text('Genymobile scrcpy 3.3.1 (Apache-2.0)\n'
            'https://github.com/Genymobile/scrcpy/releases/tag/v3.3.1\n'
            'https://github.com/Genymobile/scrcpy/tree/v3.3.1\n'
            'Upstream archive SHA-256 '+DIGESTS[archive]+'\n',encoding='ascii')
