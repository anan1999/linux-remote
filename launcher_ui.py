"""Menu-only connection panel; background discovery, no image rendering in Tk."""
import configparser
import json
import os
from pathlib import Path
import queue
import shlex
import sys
import threading
import time
import tkinter as tk
from tkinter import ttk, filedialog, messagebox
from session_tools import export_report
from device_support import parse_devices,probe_device,validate_probe
from drm_capture import APP_VERSION
from android_backend import displays


class Cancelled(Exception):pass


def default_output(outputs):
    return next((i for i,o in enumerate(outputs) if o['connector']=='DSI-1'),0)


def input_safe(outputs,selected):
    return len(outputs)==1 or (len({o['card'] for o in outputs})==1 and selected['connector']=='DSI-1')


def preference_path():
    if os.environ.get('AIX_REMOTE_PREFERENCES'):return Path(os.environ['AIX_REMOTE_PREFERENCES'])
    if sys.platform.startswith('linux'):
        return Path(os.environ.get('XDG_CONFIG_HOME',Path.home()/'.config'))/'linux-remote'/'preferences.ini'
    return Path(os.environ.get('LOCALAPPDATA',Path.home()))/'LinuxRemote'/'preferences.ini'


def friendly_error(message):
    translations=[('unauthorized','請在板端允許 ADB 授權，再按「重新整理」。'),
        ('Another Linux Remote capture','板子已有遠端擷取連線，請先關閉另一個遠端視窗，再重新連線。'),
        ('No active host display','電腦尚未偵測到可用螢幕；請接上螢幕並登入 Ubuntu 桌面後再連線。'),
        ('no permissions','USB 權限不足。請確認已安裝 Ubuntu 版及 USB 規則，登出再登入後重新插入 USB。'),
        ('offline','裝置離線，請重新插入 USB，再按「重新整理」。'),
        ('DRM access denied','目前 ADB 帳號無法存取 DRM，請管理員確認板端顯示權限。'),
        ('Unreadable DRM','板端有無法讀取的圖層，已暫停以免呈現不完整畫面。'),
        ('Capture stalled','擷取停滯，請重新連線。'),
        ('compositor exited','板端桌面已停止，請先恢復桌面再重新連線。'),
        ('root ADB','板端 ADB 需要 root 權限；請由板子的管理者啟用。'),
        ('Python 3','板端需要 Python 3.7 以上；Windows 不需要安裝 Python。'),
        ('AArch64','目前支援 Linux ARM64 板子；此裝置的 CPU 架構不相容。'),
        ('Android 5.0+','Android 需 5.0 或更新版本。'),
        ('Multiple hardware layers','此螢幕使用多個硬體影像層，暫時無法完整擷取。'),
        ('Non-linear','此螢幕的影像格式目前不支援，請選擇其他螢幕。'),
        ('libjpeg','板端缺少相容的 libjpeg.so.62。'),('libdrm','板端缺少相容的 libdrm.so.2。'),
        ('uinput','板端無法使用虛擬鍵鼠，請檢查 /dev/uinput 權限。')]
    for text,translation in translations:
        if text in message:return translation
    return '無法建立連線。請檢查 USB、板端環境及選擇的螢幕，再重新連線。'


class LauncherUI:
    def __init__(self,adb_call,display_code):
        self.adb_call,self.display_code=adb_call,display_code
        self.root=tk.Tk();self.root.title('Linux Remote '+APP_VERSION+' — USB 連線')
        self.root.geometry('720x650');self.root.minsize(680,620)
        self.closed=False;self.cancelled=False;self.running=False;self.connecting=False
        self.result=None;self.pending=None;self.fps_update=None;self.generation=0
        self.jobs=queue.Queue();self.boards=[];self.outputs=[];self.current=None
        self.preferences={}
        try:
            config=configparser.ConfigParser();config.read(preference_path(),encoding='utf-8')
            self.preferences=dict(config['last']) if config.has_section('last') else {}
        except (OSError,configparser.Error):pass
        self.metrics={}
        style=ttk.Style(self.root)
        style.theme_use('clam')
        style.configure('.',background='#f4f7fb',foreground='#163044',font=('TkDefaultFont',10))
        style.configure('TButton',padding=(10,7))
        style.configure('Action.TButton',background='#006b63',foreground='white')
        style.map('Action.TButton',background=[('disabled','#d9e3ea'),('active','#00554f')])
        style.configure('TCombobox',padding=5)
        frame=ttk.Frame(self.root,padding=24);frame.pack(fill='both',expand=True)
        ttk.Label(frame,text='Linux Remote  ·  Android + Linux',font=('Segoe UI',22,'bold')).pack(anchor='w')
        ttk.Label(frame,text='USB  /  ADB     '+APP_VERSION+'     ·     預設 720p，依負載與溫度調整更新率。',foreground='#006b63').pack(anchor='w',pady=(3,20))
        self.board=tk.StringVar();self.screen=tk.StringVar();self.fps=tk.StringVar(value=self.preferences.get('fps','30')+' FPS')
        if self.fps.get() not in ('30 FPS','60 FPS'):self.fps.set('30 FPS')
        self.quality=tk.StringVar(value='原始解析度' if self.preferences.get('max_size')=='0' else '省負載 720p')
        self.audio=tk.StringVar(value='靜音' if self.preferences.get('audio')=='False' else '播放裝置聲音')
        grid=ttk.Frame(frame);grid.pack(fill='x');grid.columnconfigure(1,weight=1)
        self.combos=[]
        for row,(label,variable) in enumerate((('USB 裝置',self.board),('顯示螢幕',self.screen),('更新率上限',self.fps),('遠端畫質',self.quality),('音訊',self.audio))):
            ttk.Label(grid,text=label).grid(row=row,column=0,sticky='w',padx=(0,16),pady=9)
            combo=ttk.Combobox(grid,textvariable=variable,state='readonly')
            combo.grid(row=row,column=1,sticky='ew',pady=9);self.combos.append(combo)
        self.combos[2]['values']=('60 FPS','30 FPS')
        self.combos[3]['values']=('省負載 720p','原始解析度')
        self.combos[4]['values']=('播放裝置聲音','靜音')
        self.combos[4].bind('<<ComboboxSelected>>',lambda _:self.status.set('按「切換裝置／螢幕」重新連線套用音訊。') if self.running else None)
        self.combos[0].bind('<<ComboboxSelected>>',lambda _:self.load_outputs())
        self.combos[1].bind('<<ComboboxSelected>>',lambda _:self.screen_hint())
        self.combos[2].bind('<<ComboboxSelected>>',lambda _:self.change_fps())
        self.status=tk.StringVar(value='正在尋找 USB 裝置…')
        ttk.Label(frame,textvariable=self.status,wraplength=560).pack(anchor='w',pady=(15,8))
        buttons=ttk.Frame(frame);buttons.pack(fill='x',pady=8)
        self.refresh_button=ttk.Button(buttons,text='重新整理',command=self.refresh);self.refresh_button.pack(side='left')
        ttk.Button(buttons,text='診斷資訊',command=self.toggle_details).pack(side='left',padx=8)
        self.disconnect_button=ttk.Button(buttons,text='中斷連線',command=self.disconnect,state='disabled');self.disconnect_button.pack(side='right',padx=(8,0))
        self.connect_button=ttk.Button(buttons,text='開始連線',style='Action.TButton',command=self.connect,state='disabled');self.connect_button.pack(side='right')
        tools=ttk.Frame(frame);tools.pack(fill='x',pady=5)
        self.shot=ttk.Button(tools,text='截圖  F9',command=lambda:self.media('snapshot'),state='disabled')
        self.shot.pack(side='left')
        self.record=ttk.Button(tools,text='錄影  F10',command=lambda:self.media('record'),state='disabled')
        self.record.pack(side='left',padx=8)
        ttk.Button(tools,text='匯出匿名診斷',command=self.export).pack(side='right')
        self.stats=tk.StringVar(value='Android 使用 scrcpy    ·    Linux 使用 DRM    ·    USB / ADB')
        ttk.Label(frame,textvariable=self.stats,foreground='#006b63',wraplength=600).pack(anchor='w',pady=5)
        self.details=ttk.Frame(frame);self.detail_text=tk.Text(self.details,height=7,wrap='word',state='disabled')
        self.detail_text.pack(fill='both',expand=True)
        self.root.protocol('WM_DELETE_WINDOW',self.close)
        self.root.after(2500,self.scan_if_empty)
        self.root.after(80,self.drain);self.root.after(100,self.refresh)

    def media(self,action):
        if self.running:self.pending=(action,None)

    def export(self):
        path=filedialog.asksaveasfilename(parent=self.root,initialfile='LinuxRemote-report.zip',defaultextension='.zip')
        if path:
            try:export_report(path,self.metrics)
            except OSError as exc:messagebox.showerror('匯出失敗',str(exc),parent=self.root)

    def toggle_details(self):
        if self.details.winfo_ismapped():self.details.pack_forget();self.root.geometry('720x650')
        else:self.details.pack(fill='both',expand=True,pady=(10,0));self.root.geometry('720x810')

    def diagnostic(self,text):
        self.detail_text.configure(state='normal');self.detail_text.delete('1.0','end')
        self.detail_text.insert('end',text);self.detail_text.configure(state='disabled')

    def thread(self,kind,function):
        generation=self.generation
        def worker():
            try:result=function();self.jobs.put((generation,kind,result,None))
            except Exception as exc:self.jobs.put((generation,kind,None,str(exc)))
        threading.Thread(target=worker,daemon=True).start()

    def scan_if_empty(self):
        if self.closed:return
        if not self.running and not self.connecting and not self.boards and not self.refresh_button.instate(['disabled']):
            self.refresh()
        self.root.after(2500,self.scan_if_empty)

    def refresh(self):
        if self.connecting:return
        self.generation+=1;self.outputs=[];self.connect_button.configure(state='disabled')
        self.refresh_button.configure(state='disabled');self.status.set('正在檢查 USB 裝置…')
        def scan():
            boards=[];errors=[]
            for device in parse_devices(self.adb_call('devices','-l').stdout):
                if device['state']!='device':errors.append(device['serial']+': '+device['state']);continue
                try:
                    info=probe_device(self.adb_call,device['serial']);reasons=validate_probe(info)
                    if reasons:errors.append(device['serial']+': '+'; '.join(reasons))
                    else:boards.append((device,info))
                except Exception as exc:errors.append(device['serial']+': '+str(exc))
            return boards,errors
        self.thread('boards',scan)

    def load_outputs(self):
        index=self.combos[0].current()
        if index<0 or index>=len(self.boards):return
        self.generation+=1;self.outputs=[];self.combos[1]['values']=();self.screen.set('正在讀取螢幕…')
        self.connect_button.configure(state='disabled');self.status.set('正在讀取板子的顯示輸出…')
        serial=self.boards[index][0]['serial']
        android=self.boards[index][1]['system']=='Android'
        def read():
            if android:
                return displays(self.adb_call('-s',serial,'shell','dumpsys display',check=False).stdout)
            result=self.adb_call('-s',serial,'shell','python3 -c '+shlex.quote(self.display_code))
            return json.loads(result.stdout)
        self.thread('outputs',read)

    def drain(self):
        if self.closed:return
        while not self.jobs.empty():
            generation,kind,value,error=self.jobs.get_nowait()
            if generation!=self.generation:continue
            self.refresh_button.configure(state='normal')
            if error:self.status.set(friendly_error(error));self.diagnostic(error);continue
            if kind=='boards':
                self.boards,errors=value
                labels=[]
                for device,info in self.boards:
                    metadata=dict(part.split(':',1) for part in device['description'].split() if ':' in part)
                    model=metadata.get('model',metadata.get('product','USB 裝置')).replace('_',' ')
                    labels.append(info['system']+'  ·  '+model+'  ·  '+device['serial'])
                self.combos[0]['values']=tuple(labels)
                self.diagnostic('\n'.join(errors) or '裝置能力檢查通過。')
                if not self.boards:
                    self.board.set('尚未找到可用的裝置');self.screen.set('請先連接板子')
                    self.status.set(friendly_error('\n'.join(errors)) if errors else '請插入 USB，完成板端 ADB 授權後按「重新整理」。')
                else:
                    preferred=self.current['serial'] if self.current else self.preferences.get('serial')
                    index=next((i for i,(d,_) in enumerate(self.boards) if d['serial']==preferred),0)
                    self.combos[0].current(index);self.load_outputs()
            elif kind=='outputs':
                self.outputs=value
                self.combos[1]['values']=tuple(o['connector']+('  ·  '+str(o['width'])+' × '+str(o['height']) if o['width'] else '  ·  預設')+
                    ('  ·  '+Path(o['card']).name if len({x['card'] for x in value})>1 else '') for o in value)
                if not value:self.screen.set('沒有啟用的螢幕');self.status.set('請先啟動板上的 AP／桌面，並確認螢幕輸出已啟用。')
                else:
                    saved=self.current or self.preferences
                    index=next((i for i,o in enumerate(value) if o['card']==saved.get('drm_card') and o['connector']==saved.get('connector')),default_output(value))
                    self.combos[1].current(index);self.connect_button.configure(state='normal');self.screen_hint()
        self.root.after(80,self.drain)

    def can_control(self,output):
        info=self.boards[self.combos[0].current()][1]
        if info['system']=='Android':return True
        return info.get('uid')==0 and info.get('uinput') and input_safe(self.outputs,output)

    def screen_hint(self):
        index=self.combos[1].current()
        if 0<=index<len(self.outputs):
            if self.outputs[index]['card']=='android':
                self.status.set('Android · 轉送音訊需 Android 11 以上，裝置本身可能靜音。')
                return
            self.status.set('準備就緒，按「開始連線」即可使用。' if self.can_control(self.outputs[index]) else
                '僅觀看 · 目前權限或螢幕配置不支援安全控制。')

    def settings(self):
        board,screen=self.combos[0].current(),self.combos[1].current()
        if not 0<=board<len(self.boards) or not 0<=screen<len(self.outputs):return None
        output=self.outputs[screen]
        return dict(serial=self.boards[board][0]['serial'],platform=self.boards[board][1]['system'],display_id=output.get('display_id',0),drm_card=output['card'],connector=output['connector'],
            audio=self.audio.get()=='播放裝置聲音',fps=int(self.fps.get().split()[0]),view_only=not self.can_control(output),
            max_size=0 if self.quality.get()=='原始解析度' else 1280)

    def remember(self,settings):
        self.preferences={name:str(value) for name,value in settings.items()}
        try:
            path=preference_path();path.parent.mkdir(parents=True,exist_ok=True)
            config=configparser.ConfigParser();config['last']=self.preferences
            with path.open('w',encoding='utf-8') as handle:config.write(handle)
        except OSError:pass

    def connect(self):
        settings=self.settings()
        if settings is None:return
        self.remember(settings)
        if self.running:self.pending=('reconnect',settings)
        else:self.result=settings;self.root.quit()

    def change_fps(self):
        if self.running:self.fps_update=int(self.fps.get().split()[0])

    def sync_fps(self,fps):
        self.fps.set(str(fps)+' FPS')
        if self.current:self.current['fps']=fps;self.remember(self.current)

    def select(self):
        self.result=None;self.cancelled=False;self.connecting=False
        self.root.deiconify();self.root.mainloop()
        return None if self.closed else self.result

    def begin(self,settings):
        self.metrics={}
        self.current=settings;self.connecting=True;self.cancelled=False
        for combo in self.combos:combo.configure(state='disabled')
        self.refresh_button.configure(state='disabled');self.connect_button.configure(state='disabled')
        self.disconnect_button.configure(state='normal',text='取消連線')
        self.status.set('正在建立連線，請稍候…');self.root.update()

    def connected(self):
        android=self.current['platform']=='Android'
        self.stats.set('Android · Alt + F 全螢幕，變更畫質或 FPS 後請按切換裝置／螢幕。' if android else 'Linux · F9 截圖，F10 錄影，F11 全螢幕')
        for button in (self.shot,self.record):button.configure(state='disabled' if android else 'normal')
        self.connecting=False;self.running=True
        for combo in self.combos:combo.configure(state='readonly')
        self.refresh_button.configure(state='normal');self.connect_button.configure(state='normal',text='切換裝置／螢幕')
        self.disconnect_button.configure(state='normal',text='中斷連線')

    def ended(self):
        self.shot.configure(state='disabled');self.record.configure(state='disabled',text='錄影  F10')
        self.running=False;self.connecting=False;self.pending=None;self.fps_update=None
        if self.closed:return
        for combo in self.combos:combo.configure(state='readonly')
        self.refresh_button.configure(state='normal');self.connect_button.configure(state='normal',text='開始連線')
        self.disconnect_button.configure(state='disabled',text='中斷連線')
        self.stats.set('選擇 Android 或 Linux 裝置後開始連線。')
        self.status.set('連線已結束，可重新選擇板子與螢幕。')

    def disconnect(self):
        if self.connecting:self.cancelled=True;self.status.set('正在取消並清理連線…')
        elif self.running:self.pending=('disconnect',None)

    def close(self):
        self.closed=True;self.cancelled=True;self.root.withdraw();self.root.quit()

    def check_cancel(self):
        if self.closed or self.cancelled:raise Cancelled()

    def wait(self,function):
        outcome=queue.Queue(maxsize=1)
        def worker():
            try:outcome.put((True,function()))
            except BaseException as exc:outcome.put((False,exc))
        threading.Thread(target=worker,daemon=True).start()
        while outcome.empty():
            self.root.update();time.sleep(.01)
        success,result=outcome.get()
        if not success:raise result
        return result

    def poll(self):
        self.root.update()
        action=('close',None) if self.closed else self.pending
        if action:self.pending=None
        fps=self.fps_update;self.fps_update=None
        return action,fps

    def live(self,label,metrics,recording):
        self.metrics=metrics
        self.record.configure(text='停止錄影  F10' if recording else '錄影  F10')
        self.status.set(self.current['connector']+' · '+label)
        def value(key,scale=1):
            v=metrics.get(key)
            return f'{v/scale:.1f}' if isinstance(v,(int,float)) else '—'
        self.stats.set(f"接收 {value('received_fps')}   解碼 {value('decoded_fps')}   顯示 {value('rendered_fps')} FPS"
                       f"    主機處理 {value('receive_to_present_ms')} ms\n板端程序 CPU {value('remote_cpu_percent')} %"
                       f"    最高溫 {value('remote_temperature',1000)} °C    重連 {metrics['video_reconnects']} 次")
        if metrics.get('last_error'):self.diagnostic(metrics['last_error'])

    def error(self,exc):
        if not self.closed:self.status.set(friendly_error(str(exc)));self.diagnostic(str(exc))

    def destroy(self):self.root.destroy()
