"""Host H.264 decoder. Decodes every reference AU; only decoded frames may drop."""
import ctypes as C

class NeedMoreData(Exception):pass

class NativeH264:
    def __init__(self):
        import av
        self.av=av;self.codec=av.CodecContext.create('h264','r')
        self.codec.thread_count=2;self.codec.thread_type='SLICE';self.frame=None

    def dimensions(self,data):
        frames=self.codec.decode(self.av.Packet(data))
        if not frames:raise NeedMoreData()
        if len(frames)!=1:raise ValueError('Expected one low latency H.264 frame per AU')
        self.frame=frames[0]
        w,h=self.frame.width,self.frame.height
        if not (0<w<=8192 and 0<h<=8192 and w*h<=16777216):raise ValueError('Invalid decoded dimensions')
        return w,h

    def decode(self,data,target,size):
        frame=self.frame.reformat(format='bgra');plane=frame.planes[0]
        width,height=size
        if len(target)<width*height*4:raise ValueError('Decode target too small')
        address=C.addressof(target)
        if plane.line_size==width*4:C.memmove(address,plane.buffer_ptr,width*height*4)
        else:
            for y in range(height):C.memmove(address+y*width*4,plane.buffer_ptr+y*plane.line_size,width*4)
        self.frame=None

    def close(self):self.frame=None;self.codec=None
