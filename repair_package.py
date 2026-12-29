"""Repair ZIP Unix metadata while preserving every packaged file's bytes."""
import argparse
from pathlib import PurePosixPath, Path
import stat
import zipfile


def repair(source,destination):
    if Path(source).resolve()==Path(destination).resolve():raise ValueError('Use a separate output ZIP')
    with zipfile.ZipFile(source) as incoming,zipfile.ZipFile(destination,'w',zipfile.ZIP_DEFLATED) as outgoing:
        seen=set()
        for old in incoming.infolist():
            path=PurePosixPath(old.filename)
            if path.is_absolute() or '..' in path.parts or old.filename in seen:
                raise ValueError('Unsafe or duplicate archive entry')
            seen.add(old.filename)
            mode=(old.external_attr>>16)&0o777
            if old.is_dir():mode=0o755
            elif path.name in ('LinuxRemote-Ubuntu-x64','LinuxRemote') or old.filename.endswith('/_ubuntu/adb'):
                mode=0o755
            elif not mode:mode=0o644
            item=zipfile.ZipInfo(old.filename,old.date_time)
            item.create_system=3
            item.external_attr=((stat.S_IFDIR if old.is_dir() else stat.S_IFREG)|mode)<<16
            item.compress_type=zipfile.ZIP_DEFLATED
            outgoing.writestr(item,incoming.read(old))


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('source');parser.add_argument('destination')
    args=parser.parse_args();repair(args.source,args.destination)
