"""Combine separately built native binaries into one relocatable folder/ZIP."""
from pathlib import Path, PurePosixPath
import shutil
import stat
import tarfile
import zipfile
from bundle_android import bundle_android
import hashlib
import json
import subprocess
import os
import re


VERSION=(Path(__file__).parent/'VERSION').read_text().strip()
QUICKSTART=f'''Linux Remote — Windows / Ubuntu USB 版

版本 {VERSION}：預設省負載 720p、30 FPS 上限；可用選單改為原始解析度。
更新後請關閉舊的遠端視窗，再開啟新版；視窗標題應顯示 {VERSION}。

請先完整解壓縮，再插上 Android 或 Linux 裝置的 USB。

Windows 10/11 x64：雙擊 LinuxRemote-Windows-x64.exe
Ubuntu x64：雙擊 LinuxRemote-Ubuntu-x64（沒有 .exe 的檔案）

選擇「USB 裝置」、「顯示螢幕」、「60 / 30 FPS」，按「開始連線」。
連線期間可調整 FPS，或切換板子／螢幕。關閉視窗會清理連線。
不需要安裝 Python、編輯 JSON 或輸入指令。
請保留整個資料夾，包括 _internal 與 _ubuntu，勿只複製啟動檔。

音訊預設播放裝置聲音，可選靜音，重新連線後套用。Android 11 以上可轉送聲音。
Linux 需要運作中的 PulseAudio 相容服務及 pactl、parec。F10 錄影不含音訊。
Android 使用 scrcpy，需允許 USB 偵錯，無需 root。更改 FPS 後按切換裝置套用。
以下快捷鍵適用於 Linux 桌面。
F9 截圖，F10 開始或停止錄影。檔案在家目錄下的 LinuxRemote。
Esc 釋放鍵鼠，點擊畫面恢復控制；F11 全螢幕；F8 切換 30/60 FPS。
多螢幕的次螢幕目前僅供觀看，避免鍵鼠誤操作主螢幕。
同一板子只允許一個擷取工作；最小化視窗會暫停擷取以節省資源。
畫面未變更時不重編／重傳；FPS 上限會依擷取成本與溫度自動調降。

首次使用仍需 USB 存取權及板端 ADB 授權。
Windows 需適合板子的 ADB USB 驅動；Ubuntu 若顯示 no permissions，
請由電腦管理者設定該板的 USB / udev 權限，再重新插入 USB。
Ubuntu 請解壓至使用者資料夾；若啟動檔無法執行，可在檔案內容的
「權限」勾選「允許作為程式執行」。須接上螢幕並登入桌面。

操作端：Windows 10/11 x64；Ubuntu 22.04 x64 已實測。
Ubuntu 24.04 尚未實測，不支援 Ubuntu ARM64 操作端。
Linux 板端需 Linux ARM64、ADB 與 DRM 權限、Python 3.7+、DRM / uinput 及相容函式庫。
其他板型需另外驗證；詳細條件見 TECHNICAL.md。
'''


def main():
    output=Path(__file__).resolve().parent/'outputs'
    stage=output/f'combined-{VERSION}/LinuxRemote'
    if stage.exists():raise SystemExit('Staging folder already exists; use a clean build output')
    shutil.copytree(output/'dist/linux-scrcpy',stage)
    (stage/'linux-scrcpy.exe').rename(stage/'LinuxRemote-Windows-x64.exe')
    (stage/'linux-remote.example.json').unlink(missing_ok=True)
    (stage/'README.md').rename(stage/'TECHNICAL.md')
    (stage/'README.txt').write_text(QUICKSTART,encoding='utf-8-sig')
    modes={}
    bundle_android(output,stage,modes)
    with tarfile.open(output/'ubuntu-portable.tar.gz','r:gz') as archive:
        for member in archive:
            parts=PurePosixPath(member.name).parts
            if not parts or parts[0]!='LinuxRemote' or '..' in parts or '\\' in member.name or ':' in member.name:
                raise ValueError('Invalid Ubuntu archive path')
            relative=Path(*parts[1:])
            if not parts[1:] or member.isdir():continue
            if not (member.isfile() or member.issym() or member.islnk()):
                raise ValueError('Unexpected Ubuntu archive entry')
            target=stage/relative
            if target.exists():raise ValueError('Package file collision: '+str(relative))
            target.parent.mkdir(parents=True,exist_ok=True)
            with archive.extractfile(member) as stream:target.write_bytes(stream.read())
            modes[relative.as_posix()]=member.mode
    (stage/'LinuxRemote').rename(stage/'LinuxRemote-Ubuntu-x64')
    modes['LinuxRemote-Ubuntu-x64']=modes.pop('LinuxRemote')
    files=('LinuxRemote-Windows-x64.exe','LinuxRemote-Ubuntu-x64',
        '_internal/libaix_capture.so','_ubuntu/libaix_capture.so')
    hashes={name:hashlib.sha256((stage/name).read_bytes()).hexdigest() for name in files}
    if hashes['_internal/libaix_capture.so']!=hashes['_ubuntu/libaix_capture.so']:
        raise ValueError('Windows and Ubuntu capture helpers differ; rebuild both from the same source')
    commit=subprocess.run(['git','-C',str(Path(__file__).parent),'rev-parse','HEAD'],
        capture_output=True,text=True,check=True).stdout.strip()
    commit=os.environ.get('LINUX_REMOTE_PUBLIC_COMMIT',commit)
    if not re.fullmatch('[0-9a-f]{40}',commit):raise ValueError('Invalid source SHA')
    (stage/'RELEASE.json').write_text(json.dumps({'version':VERSION,'source_commit':commit,
        'sha256':hashes},indent=2),encoding='utf-8')
    destination=output/'LinuxRemote-Windows-Ubuntu-x64.zip'
    with zipfile.ZipFile(destination,'w',zipfile.ZIP_DEFLATED,compresslevel=6) as archive:
        for path in sorted(stage.rglob('*')):
            if not path.is_file():continue
            relative=path.relative_to(stage).as_posix()
            mode=modes.get(relative,0o644)
            info=zipfile.ZipInfo('LinuxRemote/'+relative)
            info.create_system=3
            info.external_attr=(stat.S_IFREG|mode)<<16
            info.compress_type=zipfile.ZIP_DEFLATED
            archive.writestr(info,path.read_bytes())
    print('Built:',destination)
    print('Bytes:',destination.stat().st_size)


if __name__=='__main__':main()
