"""GPU-scaled native viewer: SDL2 streaming textures, bounded latest-frame queues."""
import ctypes as C
import io
import json
from pathlib import Path
import queue
import socket
import sys
import threading
import time
from collections import deque
from PIL import Image
from stream_protocol import read_frame,ReconnectDelay
from drm_capture import APP_VERSION
from session_tools import health, LABELS, Recording
from native_jpeg import NativeJPEG
from host_runtime import library_paths


class Rect(C.Structure):
    _fields_=[('x',C.c_int),('y',C.c_int),('w',C.c_int),('h',C.c_int)]
class KeySym(C.Structure):
    _fields_=[('scancode',C.c_int),('sym',C.c_int),('mod',C.c_uint16),('unused',C.c_uint32)]
class Key(C.Structure):
    _fields_=[('type',C.c_uint32),('stamp',C.c_uint32),('window',C.c_uint32),
              ('state',C.c_uint8),('repeat',C.c_uint8),('pad',C.c_uint16),('keysym',KeySym)]
class Motion(C.Structure):
    _fields_=[('type',C.c_uint32),('stamp',C.c_uint32),('window',C.c_uint32),('which',C.c_uint32),
              ('state',C.c_uint32),('x',C.c_int),('y',C.c_int),('dx',C.c_int),('dy',C.c_int)]
class Button(C.Structure):
    _fields_=[('type',C.c_uint32),('stamp',C.c_uint32),('window',C.c_uint32),('which',C.c_uint32),
              ('button',C.c_uint8),('state',C.c_uint8),('clicks',C.c_uint8),('pad',C.c_uint8),('x',C.c_int),('y',C.c_int)]
class Wheel(C.Structure):
    _fields_=[('type',C.c_uint32),('stamp',C.c_uint32),('window',C.c_uint32),('which',C.c_uint32),
              ('x',C.c_int),('y',C.c_int),('direction',C.c_uint32)]
class WindowEvent(C.Structure):
    _fields_=[('type',C.c_uint32),('stamp',C.c_uint32),('window',C.c_uint32),('event',C.c_uint8),
              ('pad',C.c_uint8*3),('data1',C.c_int),('data2',C.c_int)]
class Event(C.Union):
    _fields_=[('type',C.c_uint32),('key',Key),('motion',Motion),('button',Button),
              ('wheel',Wheel),('window',WindowEvent),('padding',C.c_uint8*56),('alignment',C.c_uint64)]
class RendererInfo(C.Structure):
    _fields_=[('name',C.c_char_p),('flags',C.c_uint32),('count',C.c_uint32),
              ('formats',C.c_uint32*16),('maxw',C.c_int),('maxh',C.c_int)]


SCANCODES=dict(zip(range(4,30),[30,48,46,32,18,33,34,35,23,36,37,38,50,49,24,25,16,19,31,20,22,47,17,45,21,44]))
SCANCODES.update(dict(zip(range(30,40),[2,3,4,5,6,7,8,9,10,11])))
SCANCODES.update(dict(zip(range(40,58),[28,1,14,15,57,12,13,26,27,43,43,39,40,41,51,52,53,58])))
SCANCODES.update(dict(zip(range(58,70),[59,60,61,62,63,64,65,66,67,68,87,88])))
SCANCODES.update(dict(zip(range(70,83),[99,70,119,110,102,104,111,107,109,106,105,108,103])))
SCANCODES.update(dict(zip(range(83,100),[69,98,55,74,78,96,79,80,81,75,76,77,71,72,73,82,83])))
SCANCODES.update(dict(zip(range(224,232),[29,42,56,125,97,54,100,126])))


def run_viewer(request, open_stream, serial, first_frame, duration=0, metrics_file=None, runtime=None,ui=None,initial_fps=60,view_only=False,video_codec="jpeg",video_size=None,record_stream=None):
    bundle=Path(sys.executable).parent if getattr(sys,'frozen',False) else Path(__file__).parent
    bundle=Path(runtime) if runtime is not None else bundle
    dll,jpeg_dll=library_paths(bundle)
    if video_codec=='jpeg':
        jpeg_check=NativeJPEG(jpeg_dll);jpeg_check.close()
    elif video_codec!='h264':raise ValueError('Unsupported video codec')
    sdl=C.CDLL(str(dll))
    def api(name,result,*arguments):
        function=getattr(sdl,name);function.restype=result;function.argtypes=list(arguments);return function
    pointer=C.c_void_p; integer=C.c_int; uint=C.c_uint32
    ready=api('SDL_SetMainReady',None)
    hint=api('SDL_SetHint',integer,C.c_char_p,C.c_char_p)
    init=api('SDL_Init',integer,uint);quit_sdl=api('SDL_Quit',None)
    get_error=api('SDL_GetError',C.c_char_p)
    create_window=api('SDL_CreateWindow',pointer,C.c_char_p,integer,integer,integer,integer,uint)
    destroy_window=api('SDL_DestroyWindow',None,pointer)
    minimum=api('SDL_SetWindowMinimumSize',None,pointer,integer,integer)
    get_size=api('SDL_GetWindowSize',None,pointer,C.POINTER(integer),C.POINTER(integer))
    set_title=api('SDL_SetWindowTitle',None,pointer,C.c_char_p)
    fullscreen=api('SDL_SetWindowFullscreen',integer,pointer,uint)
    capture_mouse=api('SDL_CaptureMouse',integer,integer)
    mouse_state=api('SDL_GetMouseState',uint,C.POINTER(integer),C.POINTER(integer))
    create_renderer=api('SDL_CreateRenderer',pointer,pointer,integer,uint)
    destroy_renderer=api('SDL_DestroyRenderer',None,pointer)
    renderer_info=api('SDL_GetRendererInfo',integer,pointer,C.POINTER(RendererInfo))
    output_size=api('SDL_GetRendererOutputSize',integer,pointer,C.POINTER(integer),C.POINTER(integer))
    display_bounds=api('SDL_GetDisplayBounds',integer,integer,C.POINTER(Rect))
    create_texture=api('SDL_CreateTexture',pointer,pointer,uint,integer,integer,integer)
    destroy_texture=api('SDL_DestroyTexture',None,pointer)
    lock_texture=api('SDL_LockTexture',integer,pointer,pointer,C.POINTER(pointer),C.POINTER(integer))
    unlock_texture=api('SDL_UnlockTexture',None,pointer)
    clear=api('SDL_RenderClear',integer,pointer)
    render_copy=api('SDL_RenderCopy',integer,pointer,pointer,pointer,C.POINTER(Rect))
    present=api('SDL_RenderPresent',None,pointer)
    poll=api('SDL_PollEvent',integer,C.POINTER(Event))
    ready();hint(b'SDL_WINDOWS_DPI_AWARENESS',b'permonitorv2');hint(b'SDL_RENDER_SCALE_QUALITY',b'1')
    # The legacy VidMode extension can abort SDL 2.0.20 on XWayland.
    # RandR/window scaling suffices; the viewer never changes monitor modes.
    if sys.platform.startswith('linux'):hint(b'SDL_VIDEO_X11_XVIDMODE',b'0')
    hint(b'SDL_TIMER_RESOLUTION',b'1')
    if init(0x21):raise RuntimeError(get_error().decode())
    window=renderer=texture=None
    stopped=threading.Event();raw=queue.Queue(maxsize=16 if video_codec=="h264" else 1);decoded=queue.Queue(maxsize=1)
    buffers=queue.Queue(maxsize=4)
    for _ in range(4):buffers.put(None)
    commands=queue.Queue(maxsize=256);movement=[None];movement_lock=threading.Lock()
    received=deque(maxlen=180);decoded_times=deque(maxlen=180);rendered=deque(maxlen=180)
    metrics={'received_frames':0,'decoded_frames':0,'rendered_frames':0,'dropped_before_decode':0,'dropped_before_render':0}
    state={'enabled':False,'keys':set(),'buttons':set(),'fullscreen':False,'target_fps':initial_fps,'error':''}
    width,height=video_size if video_codec=="h264" else Image.open(io.BytesIO(first_frame)).size
    workers=[];outcome=None
    stream_lock=threading.Lock();active_stream=[None]
    state.update(last_packet=time.perf_counter(),remote_error='',paused=False,transport_failed=False)
    metrics.update(decode_errors=0,video_reconnects=0,heartbeats=0,input_errors=0)

    state.update(decode_error='', latest_arrival=None)
    last_present = pending_since = last_arrival = last_jpeg = movie = None
    retry_at = 0
    notice, notice_until = '', 0

    def media(record):
        nonlocal movie, notice, notice_until
        try:
            if record and movie:
                current, movie = movie, None
                try:current.frame(last_jpeg, (width,height))
                finally:current.close()
                notice = '錄影已儲存'
            elif not last_jpeg or video_codec != 'jpeg':
                notice = '請等待 JPEG 畫面'
            else:
                folder = Path.home() / 'LinuxRemote'
                folder.mkdir(exist_ok=True)
                name = time.strftime('%Y%m%d-%H%M%S-') + str(time.time_ns()%1000000000)
                if record:
                    movie = Recording(folder/(name+'.mkv'), (width,height))
                    movie.frame(last_jpeg, (width,height))
                    notice = '錄影中 · F10 停止'
                else:
                    with (folder/(name+'.jpg')).open('xb') as handle:
                        handle.write(last_jpeg)
                    notice = '截圖已存入 ~/LinuxRemote'
        except (OSError, ValueError) as exc:
            notice = str(exc)
        notice_until = time.monotonic()+3

    def interrupt_stream():
        with stream_lock:stream=active_stream[0]
        if stream is not None:
            try:stream.fp.raw._sock.shutdown(socket.SHUT_RDWR)
            except (AttributeError,OSError):pass

    def enqueue(event):
        with movement_lock:
            if event.get('type')=='pointer' and 'button' not in event:
                movement[0]=event;return
            if event.get('type') in ('release','pointer','wheel'):movement[0]=None
        try:commands.put_nowait(event)
        except queue.Full:
            state['enabled']=False;state['error']='Input queue full; control released'
            while not commands.empty():
                try:commands.get_nowait()
                except queue.Empty:break
            commands.put_nowait({'type':'release'})

    def release():
        state['keys'].clear();state['buttons'].clear();enqueue({'type':'release'})
        capture_mouse(0)

    def latest(target,item,counter):
        if target.full():
            try:
                old=target.get_nowait();metrics[counter]+=1
                if target is decoded:buffers.put_nowait(old[0])
            except queue.Empty:pass
        target.put_nowait(item)

    def sender():
        needs_release=False
        while not stopped.is_set():
            try:event=commands.get(timeout=.002)
            except queue.Empty:
                with movement_lock:event=movement[0];movement[0]=None
                if event is None:continue
            try:
                if needs_release:
                    request('/input',{'type':'release'})
                    request('/input',{'type':'settings','fps':state['target_fps']})
                    needs_release=False
                request('/input',event)
            except Exception as exc:
                state['error']='Input connection: '+str(exc)
                state['enabled']=False;state['transport_failed']=True;needs_release=True;metrics['input_errors']+=1
                while not commands.empty():
                    try:commands.get_nowait()
                    except queue.Empty:break
                with movement_lock:movement[0]=None
                stopped.wait(.3)

    def status_reader():
        while not stopped.is_set():
            try:
                report=json.loads(request('/status'))
                state['remote_error']=report.get('error','')
                for key in ('cpu_percent','effective_fps','temperature','capture_attempts','unchanged_frames','version'):
                    metrics['remote_'+key]=report.get(key)
            except Exception:pass
            stopped.wait(2)

    def receiver():
        retry=ReconnectDelay();generation=0
        recording=open(record_stream,"wb") if record_stream else None
        while not stopped.is_set():
            if state['paused']:
                stopped.wait(.2);continue
            try:
                with open_stream() as stream:
                    generation+=1;previous_sequence=None
                    with stream_lock:active_stream[0]=stream
                    while not stopped.is_set() and not state['paused']:
                        data,info=read_frame(stream,video_codec)
                        state['last_packet']=time.perf_counter();state['error']='';retry.reset()
                        if data is None:
                            metrics['heartbeats']+=1;continue
                        arrival=time.perf_counter();state['latest_arrival']=arrival;received.append(arrival);metrics['received_frames']+=1
                        metrics['encode_ms']=info['encode_ms'];metrics['last_sequence']=info['sequence']
                        if recording:recording.write(data)
                        if video_codec=='h264':
                            if previous_sequence is not None and info['sequence']!=previous_sequence+1:raise ValueError('H.264 reference frame missing')
                            previous_sequence=info['sequence']
                            raw.put((data,time.perf_counter(),generation),timeout=.5)
                        else:latest(raw,(data,time.perf_counter()),'dropped_before_decode')
            except Exception as exc:state['error']='Video connection: '+str(exc)
            finally:
                with stream_lock:active_stream[0]=None
            if not stopped.is_set() and not state['paused']:
                metrics['video_reconnects']+=1;stopped.wait(retry.failed())

        if recording:recording.close()

    def decoder():
        if video_codec=='h264':
            from native_h264 import NativeH264,NeedMoreData
            jpeg=NativeH264();generation=None
        else:jpeg=NativeJPEG(jpeg_dll)
        try:
            while not stopped.is_set():
                try:item=raw.get(timeout=.2)
                except queue.Empty:continue
                data,arrived=item[:2]
                if video_codec=='h264' and item[2]!=generation:
                    jpeg.close();jpeg=NativeH264();generation=item[2]
                target=None
                try:
                    started=time.perf_counter();size=jpeg.dimensions(data)
                    target=buffers.get(timeout=.2)
                    if target is None or len(target)!=size[0]*size[1]*4:
                        target=C.create_string_buffer(size[0]*size[1]*4)
                    jpeg.decode(data,target,size)
                    decoded_times.append(time.perf_counter());metrics['decoded_frames']+=1
                    metrics['decode_ms']=(time.perf_counter()-started)*1000
                    latest(decoded,(target,size,arrived,data),'dropped_before_render')
                    target=None
                except Exception as exc:
                    if target is not None:buffers.put_nowait(target)
                    if video_codec=='h264' and isinstance(exc,NeedMoreData):continue
                    state['decode_error']=str(exc) or 'decode failed';metrics['decode_errors']+=1
        finally:jpeg.close()

    def point(x,y,clamp=False):
        w,h=integer(),integer();get_size(window,C.byref(w),C.byref(h))
        ratio=min(w.value/width,h.value/height)
        if ratio<=0:return None
        nx=(x-(w.value-width*ratio)/2)/(width*ratio)
        ny=(y-(h.value-height*ratio)/2)/(height*ratio)
        if clamp or (0<=nx<=1 and 0<=ny<=1):return max(0,min(1,nx)),max(0,min(1,ny))

    try:
        bounds=Rect()
        if display_bounds(0,C.byref(bounds)) or bounds.w<=0 or bounds.h<=0:
            raise RuntimeError('No active host display. Connect a monitor and log into the Ubuntu desktop.')
        window=create_window(('Linux Remote '+APP_VERSION+' — '+serial).encode(),0x2fff0000,0x2fff0000,1120,630,0x2024)
        if not window:raise RuntimeError(get_error().decode())
        minimum(window,640,360)
        renderer=create_renderer(window,-1,2 if video_codec=="h264" else 2|4)
        if not renderer:raise RuntimeError('GPU renderer unavailable: '+get_error().decode())
        info=RendererInfo();renderer_info(renderer,C.byref(info));metrics['renderer']=info.name.decode()
        metrics['accelerated']=bool(info.flags&2)
        if not metrics['accelerated']:raise RuntimeError('Hardware accelerated renderer required')
        texture=create_texture(renderer,0x16161804,1,width,height) # native RGB888/BGRX streaming texture
        if not texture:raise RuntimeError(get_error().decode())
        for target in (sender,receiver,decoder,status_reader):
            worker=threading.Thread(target=target,daemon=True);worker.start();workers.append(worker)
        started=time.perf_counter();next_status=next_pulse=next_ui=0;event=Event()
        if first_frame is not None:latest(raw,(first_frame,time.perf_counter()),'dropped_before_decode')
        while not stopped.is_set():
            now=time.perf_counter()
            if duration and now-started>=duration:break
            arrival = state['latest_arrival']
            if arrival is not None and (last_arrival is None or arrival > last_arrival) and pending_since is None:
                pending_since = arrival
            status = health(now,state,last_present,pending_since)
            if status in ('decode','stalled','offline') and now >= retry_at:
                interrupt_stream()
                retry_at = now + 4
            if state['transport_failed'] or (state['enabled'] and status != 'ready'):
                state['enabled']=False;release();state['transport_failed']=False
            if ui is not None and now>=next_ui:
                action,fps=ui.poll();next_ui=now+.08
                if fps:
                    state['target_fps']=fps;enqueue({'type':'settings','fps':fps});ui.sync_fps(fps)
                if action and action[0] in ('snapshot','record'):
                    media(action[0]=='record')
                    action=None
                if action:outcome=action;stopped.set();break
            while poll(C.byref(event)):
                if event.type==0x100:stopped.set();break
                if event.type==0x200:
                    if event.window.event==7:
                        state['paused']=True;state['enabled']=False;release();interrupt_stream()
                    if event.window.event in (6,9):state['paused']=False
                    if event.window.event==13:state['enabled']=False;release()
                    if event.window.event==14:stopped.set();break
                elif event.type in (0x300,0x301):
                    down=event.type==0x300;scan=event.key.keysym.scancode
                    if scan==61 and event.key.keysym.mod&0x300:stopped.set();break # local Alt+F4
                    if scan==41:
                        if down:state['enabled']=False;release();state['fullscreen']=False;fullscreen(window,0)
                    elif scan in (66,67):
                        if down and not event.key.repeat:media(scan==67)
                    elif scan==68:
                        if down and not event.key.repeat:
                            state['fullscreen']=not state['fullscreen'];fullscreen(window,0x1001 if state['fullscreen'] else 0)
                    elif scan==65:
                        if down and not event.key.repeat:
                            state['target_fps']=30 if state['target_fps']==60 else 60
                            enqueue({'type':'settings','fps':state['target_fps']})
                            if ui:ui.sync_fps(state['target_fps'])
                    elif state['enabled'] and scan in SCANCODES:
                        code=SCANCODES[scan]
                        if down and code in state['keys']:continue
                        (state['keys'].add if down else state['keys'].discard)(code)
                        enqueue({'type':'key','code':code,'down':down})
                elif event.type==0x400 and state['enabled']:
                    p=point(event.motion.x,event.motion.y,bool(state['buttons']))
                    if p:enqueue({'type':'pointer','x':p[0],'y':p[1]})
                elif not view_only and status=='ready' and event.type in (0x401,0x402) and event.button.button in (1,2,3):
                    down=event.type==0x401
                    p=point(event.button.x,event.button.y,not down)
                    if p:
                        if down:state['enabled']=True;capture_mouse(1)
                        number={1:0,2:1,3:2}[event.button.button]
                        (state['buttons'].add if down else state['buttons'].discard)(number)
                        enqueue({'type':'pointer','x':p[0],'y':p[1],'button':number,'down':down})
                        if not state['buttons']:capture_mouse(0)
                elif event.type==0x403 and state['enabled']:
                    x,y=integer(),integer();mouse_state(C.byref(x),C.byref(y));p=point(x.value,y.value)
                    if p:enqueue({'type':'wheel','x':p[0],'y':p[1],'value':max(-10,min(10,event.wheel.y)), 'absolute':True})
            if now>=next_pulse:enqueue({'type':'pulse'});next_pulse=now+1
            try:pixels,size,arrived,encoded=decoded.get_nowait()
            except queue.Empty:pixels=None
            if pixels is not None:
                if size!=(width,height):
                    destroy_texture(texture);width,height=size
                    texture=create_texture(renderer,0x16161804,1,width,height)
                    if not texture:raise RuntimeError(get_error().decode())
                upload=time.perf_counter();destination=pointer();pitch=integer()
                if lock_texture(texture,None,C.byref(destination),C.byref(pitch)):
                    raise RuntimeError(get_error().decode())
                try:
                    if pitch.value==width*4:C.memmove(destination,pixels,len(pixels))
                    else:
                        source=C.addressof(pixels)
                        for y in range(height):C.memmove(destination.value+y*pitch.value,source+y*width*4,width*4)
                finally:unlock_texture(texture)
                buffers.put_nowait(pixels)
                w,h=integer(),integer();output_size(renderer,C.byref(w),C.byref(h))
                ratio=min(w.value/width,h.value/height)
                rect=Rect(round((w.value-width*ratio)/2),round((h.value-height*ratio)/2),round(width*ratio),round(height*ratio))
                if clear(renderer) or render_copy(renderer,texture,None,C.byref(rect)):
                    raise RuntimeError(get_error().decode())
                present(renderer)
                if last_present is None and not view_only and status=='starting':
                    state['enabled']=True
                last_present=time.perf_counter()
                last_arrival=arrived
                pending_since=None
                state['decode_error']=''
                last_jpeg=encoded if video_codec=='jpeg' else None
                if movie:
                    try:movie.frame(encoded,size)
                    except (ValueError,OSError) as exc:
                        notice,notice_until=str(exc),now+4
                        try:movie.close()
                        except OSError:pass
                        movie=None
                rendered.append(time.perf_counter());metrics['rendered_frames']+=1
                metrics['upload_present_ms']=(time.perf_counter()-upload)*1000
                metrics['receive_to_present_ms']=(time.perf_counter()-arrived)*1000
                metrics['width'],metrics['height']=width,height
            else:time.sleep(.001)
            if now>=next_status:
                for name,samples in (('received_fps',received),('decoded_fps',decoded_times),('rendered_fps',rendered)):
                    values=[stamp for stamp in list(samples) if now-stamp<=2];metrics[name]=(len(values)-1)/(values[-1]-values[0]) if len(values)>1 and now-values[-1]<2 else 0
                freshness=now-received[-1] if received else 999
                control='僅觀看' if view_only else '控制中' if state['enabled'] else '點擊恢復控制'
                label=(f'{metrics["rendered_fps"]:.1f} FPS · {width}×{height} · {control}') if freshness<2 else (
                    '畫面暫停：'+state['remote_error'] if state['remote_error'] else
                    '已連線 · 畫面未變更' if now-state['last_packet']<3 else '串流中斷，重新連線中…')
                if status != 'ready':label=LABELS[status]
                elif freshness>=2:label='已連線 · 靜態畫面 · '+control
                if movie:label+=' · REC'
                if now<notice_until:label+=' · '+notice
                metrics['health']=status
                set_title(window,(f'Linux Remote {APP_VERSION} — {serial} | {label} | F11 全螢幕 · F8 30/60 FPS · Esc 釋放').encode())
                metrics['last_error']=state['remote_error'] or state['decode_error'] or state['error']
                if ui:ui.live(label,metrics.copy(),bool(movie))
                if metrics_file:
                    path=Path(metrics_file);path.parent.mkdir(parents=True,exist_ok=True)
                    temporary=path.with_suffix('.tmp');temporary.write_text(json.dumps(metrics,indent=2));temporary.replace(path)
                next_status=now+1
    finally:
        stopped.set()
        if movie:
            try:
                if last_jpeg:movie.frame(last_jpeg,(width,height))
                movie.close()
            except (ValueError,OSError):pass
        interrupt_stream()
        for worker in workers:worker.join(4)
        try:request('/input',{'type':'release'})
        except Exception:pass
        if texture:destroy_texture(texture)
        if renderer:destroy_renderer(renderer)
        if window:destroy_window(window)
        quit_sdl()
    return outcome or ('close',None)

