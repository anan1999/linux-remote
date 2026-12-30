"""Portable ADB discovery and read-only target capability checks."""
import json
import os
from pathlib import Path
import shlex
import shutil
import sys

PROBE = r'''
import ctypes,json,os,platform,subprocess,glob
def command(args):
 try:return subprocess.run(args,stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,timeout=3,universal_newlines=True).stdout.strip()
 except (OSError,subprocess.TimeoutExpired):return ''
libraries={}
for name in ('libdrm.so.2','libjpeg.so.62'):
 try:ctypes.CDLL(name);libraries[name]=True
 except OSError:libraries[name]=False
temperatures=[]
for path in glob.glob('/sys/class/thermal/thermal_zone*/temp'):
 try:
  value=int(open(path).read())
  if 1000<=value<=150000:temperatures.append(value)
 except (OSError,ValueError):pass
print(json.dumps(dict(system=platform.system(),machine=platform.machine(),uid=os.geteuid(),
 libc=platform.libc_ver(),
 android_sdk=command(['getprop','ro.build.version.sdk']),
 python=platform.python_version(),weston_pid=command(['pidof','weston']),
 drm_access=any(os.access(p,os.R_OK|os.W_OK) for p in glob.glob('/dev/dri/card[0-9]*')),
 cards=sorted(glob.glob('/dev/dri/card[0-9]*')),uinput=os.access('/dev/uinput',os.W_OK),
 libraries=libraries,temperature=max(temperatures) if temperatures else None,
 temporary=next((p for p in ('/data/local/tmp','/tmp') if os.path.isdir(p) and os.access(p,os.W_OK)),None))))
'''


def resolve_adb(bundle, explicit=None, environment=None):
    environment = os.environ if environment is None else environment
    if explicit:
        candidate=Path(explicit).expanduser()
        if candidate.is_file():return str(candidate.resolve())
        candidate=shutil.which(str(explicit))
        if candidate:return candidate
        raise RuntimeError('ADB path does not exist: '+str(explicit))
    configured=environment.get('AIX_REMOTE_ADB')
    if configured:return resolve_adb(bundle,configured,environment)
    executable='adb.exe' if sys.platform=='win32' else 'adb'
    local=Path(bundle)/executable
    if local.is_file():return str(local)
    if sys.platform.startswith('linux') and getattr(sys,'frozen',False):
        local=Path(sys._MEIPASS)/'adb'
        if local.is_file():return str(local)
    candidate=shutil.which('adb')
    if candidate:return candidate
    for name in ('ANDROID_HOME','ANDROID_SDK_ROOT'):
        if environment.get(name):
            candidate=Path(environment[name])/'platform-tools'/executable
            if candidate.is_file():return str(candidate)
    raise RuntimeError('ADB not found. Install the Ubuntu package or keep the bundled ADB beside the application.')


def parse_devices(output):
    devices=[]
    for line in output.splitlines():
        fields=line.split()
        if not fields or fields[0] in ('List','*') or len(fields)<2:continue
        if fields[1] not in ('device','offline','unauthorized','no'):continue
        devices.append({'serial':fields[0],'state':fields[1],'description':' '.join(fields[2:])})
    return devices


def restore_forward(adb_call,serial,local_port,remote_port,pid,session):
    """Restore only this live session's ADB tunnel after a USB reconnect."""
    command=adb_call('-s',serial,'shell','cat /proc/'+str(pid)+'/cmdline',check=False,timeout=3)
    if command.returncode or session+'/board_server.py' not in command.stdout:
        raise RuntimeError('Board capture stopped; reconnect from the connection menu')
    local='tcp:'+str(local_port);target='tcp:'+str(remote_port)
    for line in adb_call('forward','--list',timeout=3).stdout.splitlines():
        fields=line.split()
        if len(fields)==3 and fields[1]==local:
            if fields==[serial,local,target]:return False
            raise RuntimeError('ADB port is owned by another session')
    adb_call('-s',serial,'forward','--no-rebind',local,target,timeout=3)
    return True


def resolve_runtime(bundle, explicit=None):
    if sys.platform.startswith('linux'):
        from host_runtime import library_paths
        directory=Path(explicit or os.environ.get('AIX_REMOTE_RUNTIME_DIR') or bundle)
        library_paths(directory)  # Fail before deploying anything to the board.
        return directory
    candidates=[Path(explicit)] if explicit else [Path(bundle)]
    if not explicit:
        if os.environ.get('AIX_REMOTE_RUNTIME_DIR'):candidates.append(Path(os.environ['AIX_REMOTE_RUNTIME_DIR']))
        if not getattr(sys,'frozen',False):
            candidates.append(Path(__file__).resolve().parent/'outputs/dist/linux-scrcpy')
    for candidate in candidates:
        if all((candidate/name).is_file() for name in ('SDL2.dll','turbojpeg.dll')):return candidate
    raise RuntimeError('SDL2.dll and turbojpeg.dll must be beside the EXE or in --runtime-dir / AIX_REMOTE_RUNTIME_DIR')


def validate_probe(info):
    reasons=[]
    if info.get('system')=='Android':
        return [] if str(info.get('android_sdk')).isdigit() and int(info['android_sdk'])>=21 else ['Android 5.0+ required']
    if info.get('system')!='Linux' or info.get('android_sdk'):reasons.append('Inconsistent Linux probe')
    if info.get('machine') not in ('aarch64','arm64'):reasons.append('Linux AArch64 required by the bundled capture helper')
    if info.get('libc') and info['libc'][0] and info['libc'][0]!='glibc':reasons.append('glibc required by the bundled capture helper')
    if info.get('uid')!=0 and not info.get('drm_access'):reasons.append('DRM access denied for this ADB user')
    if info.get('python'):
        try:
            if tuple(int(v) for v in info['python'].split('.')[:2])<(3,7):reasons.append('Python 3.7 or newer required on the Linux board')
        except (ValueError,AttributeError):reasons.append('invalid Python version report')
    if not info.get('cards'):reasons.append('no DRM card found')
    if info.get('temporary') not in ('/data/local/tmp','/tmp'):reasons.append('no supported writable temporary directory')
    for library in ('libdrm.so.2','libjpeg.so.62'):
        if not info.get('libraries',{}).get(library):reasons.append('missing '+library)
    return reasons


def probe_device(adb_call, serial):
    android=adb_call('-s',serial,'shell','getprop ro.build.version.sdk',check=False)
    if android.stdout.strip().isdigit():return dict(system='Android',android_sdk=android.stdout.strip())
    result=adb_call('-s',serial,'shell','python3 -c '+shlex.quote(PROBE),check=False)
    if result.returncode:raise RuntimeError('Python 3 capability probe failed; install Python 3 on the Linux board')
    try:return json.loads(result.stdout.strip())
    except (ValueError,TypeError):raise RuntimeError('Board did not return a valid Python 3 capability report')


def discover(adb_call, selected=None, choose=None):
    devices=parse_devices(adb_call('devices','-l').stdout)
    if selected:
        devices=[device for device in devices if device['serial']==selected]
        if not devices:raise RuntimeError('Requested ADB serial is not connected: '+selected)
    compatible=[];rejected=[]
    for device in devices:
        if device['state']!='device':
            rejected.append(device['serial']+': '+device['state']);continue
        try:
            info=probe_device(adb_call,device['serial']);reasons=validate_probe(info)
            if reasons:rejected.append(device['serial']+': '+'; '.join(reasons))
            else:compatible.append((device,info))
        except (RuntimeError,OSError) as exc:rejected.append(device['serial']+': '+str(exc))
    if not compatible:
        raise RuntimeError('No compatible Android or Linux device.\n'+'\n'.join(rejected or ['No ADB devices connected. Check USB cable, drivers and ADB authorization.']))
    if len(compatible)>1:
        if not choose:
            raise RuntimeError('Multiple compatible Android or Linux devices; specify --serial:\n'+'\n'.join(d['serial'] for d,_ in compatible))
        serial=choose([d for d,_ in compatible])
        compatible=[pair for pair in compatible if pair[0]['serial']==serial]
        if len(compatible)!=1:raise RuntimeError('No Linux board selected')
    return compatible[0][0]['serial'],compatible[0][1]
