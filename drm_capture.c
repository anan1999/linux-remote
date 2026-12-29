#define _GNU_SOURCE
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <errno.h>
#include <fcntl.h>
#include <unistd.h>
#include <sys/ioctl.h>
#include <sys/mman.h>
#include <sys/stat.h>
#include <setjmp.h>
#include <jpeglib.h>

/* Public libdrm ABI declarations, so the BSP's own libdrm is used at runtime. */
typedef struct { int nf; uint32_t *f; int nc; uint32_t *c;
 int no; uint32_t *o; int ne; uint32_t *e; uint32_t minw,maxw,minh,maxh; } Resources;
typedef struct { uint32_t id,encoder,type,type_id; int connection;
 uint32_t mmw,mmh; int subpixel,nm; void *modes; int np; uint32_t *props;
 uint64_t *values; int ne; uint32_t *encoders; } Connector;
typedef struct { uint32_t id,type,crtc,possible,clones; } Encoder;
typedef struct { uint32_t count; uint32_t *ids; } Planes;
typedef struct { uint32_t count; uint32_t *formats; uint32_t id,crtc,fb,cx,cy,x,y,possible,gamma; } Plane;
typedef struct { uint32_t count; uint32_t *props; uint64_t *values; } ObjectProperties;
typedef struct { uint32_t id,flags; char name[32]; int count_values; uint64_t *values;
 int count_enums; void *enums; int count_blobs; uint32_t *blobs; } Property;
extern int drmSetClientCap(int,uint64_t,uint64_t);
extern Resources *drmModeGetResources(int);
extern void drmModeFreeResources(Resources *);
extern Connector *drmModeGetConnector(int,uint32_t);
extern void drmModeFreeConnector(Connector *);
extern Encoder *drmModeGetEncoder(int,uint32_t);
extern void drmModeFreeEncoder(Encoder *);
extern Planes *drmModeGetPlaneResources(int);
extern void drmModeFreePlaneResources(Planes *);
extern Plane *drmModeGetPlane(int,uint32_t);
extern void drmModeFreePlane(Plane *);
extern ObjectProperties *drmModeObjectGetProperties(int,uint32_t,uint32_t);
extern void drmModeFreeObjectProperties(ObjectProperties *);
extern Property *drmModeGetProperty(int,uint32_t);
extern void drmModeFreeProperty(Property *);

typedef struct { uint32_t id,w,h,format,flags,handles[4],pitches[4],offsets[4]; uint64_t modifiers[4]; } FB;
typedef struct { uint32_t handle,flags; int32_t fd; } Prime;
typedef struct { uint32_t handle,pad; } GemClose;
typedef struct { uint64_t flags; } Sync;
#define FOURCC(a,b,c,d) ((uint32_t)(a)|((uint32_t)(b)<<8)|((uint32_t)(c)<<16)|((uint32_t)(d)<<24))
#define GET_FB _IOWR('d',0xce,FB)
#define GET_PRIME _IOWR('d',0x2d,Prime)
#define CLOSE_GEM _IOW('d',0x09,GemClose)
#define DMA_SYNC _IOW('b',0,Sync)
#define DRM_PLANE_OBJECT 0xeeeeeeeeu
#define MAX_LAYERS 12

typedef struct { struct jpeg_error_mgr base; jmp_buf jump; char message[JMSG_LENGTH_MAX]; } JError;
typedef struct { ino_t inode; int fd; void *map; size_t size; unsigned age; } Mapping;
typedef struct { uint32_t plane,ids[9]; } GeometryCache;
typedef struct {
 int fd; uint32_t crtc,plane,max_size; unsigned age;
 Mapping maps[8]; unsigned char *pixels; size_t capacity;
 unsigned char *previous; size_t previous_size; uint32_t previous_w,previous_h;
 GeometryCache geometry[24];
 char error[256];
} Capture;
typedef struct {
 FB fb; uint32_t plane;
 int32_t x,y; uint32_t w,h,sx,sy,sw,sh,z;
 int geometry_valid;
} Layer;

static void jpeg_failed(j_common_ptr jpeg) {
 JError *error=(JError *)jpeg->err;
 (*jpeg->err->format_message)(jpeg,error->message);
 longjmp(error->jump,1);
}

const char *aix_capture_error(Capture *c) { return c?c->error:"Capture initialization failed"; }
void aix_capture_set_max_size(Capture *c,uint32_t size) { if(c)c->max_size=size; }

void aix_capture_close(Capture *c) {
 if(!c)return;
 for(int i=0;i<8;i++)if(c->maps[i].map) {
  munmap(c->maps[i].map,c->maps[i].size);close(c->maps[i].fd);
 }
 if(c->fd>=0)close(c->fd);
 free(c->pixels);free(c->previous);free(c);
}

static const char *connector_type(uint32_t type) {
 switch(type) {
  case 1:return "VGA";case 7:return "LVDS";case 10:return "DP";
  case 11:return "HDMI-A";case 12:return "HDMI-B";case 14:return "eDP";
  case 15:return "Virtual";case 16:return "DSI";case 17:return "DPI";
  default:return "Unknown";
 }
}

Capture *aix_capture_open(const char *card,const char *selected) {
 Capture *c=calloc(1,sizeof(*c));if(!c)return NULL;
 c->fd=open(card,O_RDWR|O_CLOEXEC);
 if(c->fd<0){snprintf(c->error,sizeof(c->error),"Open DRM: %s",strerror(errno));return c;}
 drmSetClientCap(c->fd,2,1); /* Universal planes on this fd only. */
 drmSetClientCap(c->fd,3,1); /* Read atomic plane geometry without changing KMS. */
 Resources *r=drmModeGetResources(c->fd);
 uint32_t only=0,preferred=0;int active=0;char names[160]={0};
 if(r) {
  for(int i=0;i<r->no;i++) {
   Connector *connector=drmModeGetConnector(c->fd,r->o[i]);
   if(!connector)continue;
   if(connector->connection==1 && connector->encoder) {
    Encoder *encoder=drmModeGetEncoder(c->fd,connector->encoder);
    if(encoder) {
     if(encoder->crtc) {
      char name[40];snprintf(name,sizeof(name),"%s-%u",connector_type(connector->type),connector->type_id);
      size_t used=strlen(names);snprintf(names+used,sizeof(names)-used,"%s%s",used?", ":"",name);
      active++;only=encoder->crtc;
      if(!strcmp(name,"DSI-1"))preferred=encoder->crtc;
      if(selected && *selected && !strcmp(name,selected))c->crtc=encoder->crtc;
     }
     drmModeFreeEncoder(encoder);
    }
   }
   drmModeFreeConnector(connector);
  }
  drmModeFreeResources(r);
 }
 if((!selected || !*selected) && !c->crtc)c->crtc=preferred?preferred:(active==1?only:0);
 if(!c->crtc)snprintf(c->error,sizeof(c->error),"Select an active output with --connector. Active: %s",*names?names:"none");
 return c;
}

static void close_handles(Capture *c,FB *fb) {
 for(int i=0;i<4;i++)if(fb->handles[i]) {
  int duplicate=0;for(int j=0;j<i;j++)if(fb->handles[j]==fb->handles[i])duplicate=1;
  if(!duplicate){GemClose close={fb->handles[i],0};ioctl(c->fd,CLOSE_GEM,&close);}
 }
 memset(fb->handles,0,sizeof(fb->handles));
}

static void layer_geometry(Capture *c,Layer *layer,const Plane *plane) {
 static const char *names[9]={"CRTC_X","CRTC_Y","CRTC_W","CRTC_H",
                               "SRC_X","SRC_Y","SRC_W","SRC_H","zpos"};
 layer->x=(int32_t)plane->cx;layer->y=(int32_t)plane->cy;
 layer->w=layer->fb.w;layer->h=layer->fb.h;
 layer->sw=layer->fb.w<<16;layer->sh=layer->fb.h<<16;
 ObjectProperties *properties=drmModeObjectGetProperties(c->fd,plane->id,DRM_PLANE_OBJECT);
 if(!properties)return;
 GeometryCache *cache=NULL;
 for(unsigned i=0;i<24;i++)if(c->geometry[i].plane==plane->id) {cache=&c->geometry[i];break;}
 if(!cache)for(unsigned i=0;i<24;i++)if(!c->geometry[i].plane) {
  cache=&c->geometry[i];cache->plane=plane->id;break;
 }
 if(cache && !cache->ids[0]) {
  for(uint32_t i=0;i<properties->count;i++) {
   Property *p=drmModeGetProperty(c->fd,properties->props[i]);
   if(!p)continue;
   for(unsigned k=0;k<9;k++)if(!strcmp(p->name,names[k]))cache->ids[k]=p->id;
   drmModeFreeProperty(p);
  }
 }
 uint64_t values[9]={0};unsigned found=0;
 if(cache)for(unsigned k=0;k<9;k++)if(cache->ids[k])
  for(uint32_t i=0;i<properties->count;i++)if(properties->props[i]==cache->ids[k]) {
   values[k]=properties->values[i];found|=1u<<k;break;
  }
 if((found&0xffu)==0xffu) {
  layer->x=(int32_t)values[0];layer->y=(int32_t)values[1];
  layer->w=(uint32_t)values[2];layer->h=(uint32_t)values[3];
  layer->sx=(uint32_t)values[4];layer->sy=(uint32_t)values[5];
  layer->sw=(uint32_t)values[6];layer->sh=(uint32_t)values[7];
  layer->geometry_valid=1;
 }
 if(found&(1u<<8))layer->z=(uint32_t)values[8];
 drmModeFreeObjectProperties(properties);
}

static int get_layers(Capture *c,Layer layers[MAX_LAYERS],unsigned *count) {
 Planes *planes=drmModeGetPlaneResources(c->fd);
 if(!planes)return -1;
 *count=0;int incomplete=0;
 for(uint32_t i=0;i<planes->count;i++) {
  Plane *p=drmModeGetPlane(c->fd,planes->ids[i]);
  if(!p){incomplete=1;continue;}
  if(p->crtc==c->crtc && p->fb) {
   FB candidate={.id=p->fb};
   if(ioctl(c->fd,GET_FB,&candidate)==0) {
    if((candidate.w>256 || candidate.h>256 || candidate.format==FOURCC('N','V','1','2')) && *count<MAX_LAYERS) {
     Layer *layer=&layers[(*count)++];
     memset(layer,0,sizeof(*layer));layer->fb=candidate;layer->plane=p->id;
     layer_geometry(c,layer,p);
    } else {
     if(*count>=MAX_LAYERS)incomplete=1;
     close_handles(c,&candidate);
    }
   } else incomplete=1;
  }
  drmModeFreePlane(p);
 }
 drmModeFreePlaneResources(planes);
 if(incomplete) {
  for(unsigned k=0;k<*count;k++)close_handles(c,&layers[k].fb);
  snprintf(c->error,sizeof(c->error),"Unreadable DRM plane or too many layers; preview paused");
  return -1;
 }
 if(!*count){snprintf(c->error,sizeof(c->error),"No readable primary scanout framebuffer");return -1;}
 if(*count>1)for(unsigned i=0;i<*count;i++)if(!layers[i].geometry_valid) {
  snprintf(c->error,sizeof(c->error),"Multiple hardware layers need readable atomic plane geometry");
  for(unsigned k=0;k<*count;k++)close_handles(c,&layers[k].fb);
  return -1;
 }
 return 0;
}

static Mapping *map_buffer(Capture *c,FB *fb) {
 int split_nv12=fb->format==FOURCC('N','V','1','2') &&
                fb->handles[1] && fb->handles[1]!=fb->handles[0];
 Prime prime={fb->handles[0],O_CLOEXEC|O_RDWR,-1};
 int rc=ioctl(c->fd,GET_PRIME,&prime);close_handles(c,fb);
 if(rc<0){snprintf(c->error,sizeof(c->error),"Export framebuffer: %s",strerror(errno));return NULL;}
 struct stat st;
 if(fstat(prime.fd,&st)<0){close(prime.fd);return NULL;}
 size_t size=(size_t)fb->offsets[0]+(size_t)fb->pitches[0]*fb->h;
 if(fb->format==FOURCC('N','V','1','2')) {
  if(split_nv12) {
   snprintf(c->error,sizeof(c->error),"Multi-object NV12 scanout unsupported");
   close(prime.fd);return NULL;
  }
  size_t uv_end=(size_t)fb->offsets[1]+(size_t)fb->pitches[1]*((fb->h+1)/2);
  if(uv_end>size)size=uv_end;
 }
 Mapping *oldest=&c->maps[0];
 for(int i=0;i<8;i++) {
  Mapping *m=&c->maps[i];
  if(m->map && m->inode==st.st_ino && m->size==size) {
   close(prime.fd);m->age=++c->age;return m;
  }
  if(!m->map || (oldest->map && m->age<oldest->age))oldest=m;
 }
 if(oldest->map){munmap(oldest->map,oldest->size);close(oldest->fd);memset(oldest,0,sizeof(*oldest));}
 void *map=mmap(NULL,size,PROT_READ,MAP_SHARED,prime.fd,0);
 if(map==MAP_FAILED){snprintf(c->error,sizeof(c->error),"Map framebuffer: %s",strerror(errno));close(prime.fd);return NULL;}
 *oldest=(Mapping){st.st_ino,prime.fd,map,size,++c->age};return oldest;
}

static int rgb_format(uint32_t format) {
 return format==FOURCC('A','B','2','4') || format==FOURCC('X','B','2','4') ||
        format==FOURCC('A','R','2','4') || format==FOURCC('X','R','2','4');
}

static unsigned char clamp_color(int value) {
 return value<0?0:value>255?255:(unsigned char)value;
}

static int composite_layer(Capture *c,Layer *layer,uint32_t output_w,uint32_t output_h) {
 FB *fb=&layer->fb;
 int rgb=rgb_format(fb->format),nv12=fb->format==FOURCC('N','V','1','2');
 if(!rgb && !nv12) {
  snprintf(c->error,sizeof(c->error),"Unsupported scanout layer format: %08x",fb->format);
  return -1;
 }
 if(!fb->w || !fb->h || fb->w>8192 || fb->h>8192 || !layer->w || !layer->h ||
    fb->modifiers[0] || fb->pitches[0]<fb->w*(rgb?4u:1u) ||
    (nv12 && (fb->modifiers[1] || fb->pitches[1]<fb->w))) {
  snprintf(c->error,sizeof(c->error),"Non-linear or invalid scanout layer; refusing incorrect pixels");
  return -1;
 }
 Mapping *mapping=map_buffer(c,fb);if(!mapping)return -1;
 Sync sync={1};int synced=ioctl(mapping->fd,DMA_SYNC,&sync)==0;
 const unsigned char *src=(unsigned char *)mapping->map+fb->offsets[0];
 const unsigned char *uv=nv12?(unsigned char *)mapping->map+fb->offsets[1]:NULL;
 if((fb->format==FOURCC('A','B','2','4') || fb->format==FOURCC('X','B','2','4')) &&
    layer->x==0 && layer->y==0 && layer->w==output_w && layer->h==output_h &&
    fb->w==output_w && fb->h==output_h && !layer->sx && !layer->sy &&
    layer->sw==(output_w<<16) && layer->sh==(output_h<<16)) {
  if(fb->pitches[0]==output_w*4)memcpy(c->pixels,src,(size_t)output_w*output_h*4);
  else for(uint32_t y=0;y<output_h;y++)
   memcpy(c->pixels+(size_t)y*output_w*4,src+(size_t)y*fb->pitches[0],output_w*4);
  if(synced){sync.flags=5;ioctl(mapping->fd,DMA_SYNC,&sync);}
  return 0;
 }
 int64_t left=layer->x<0?0:layer->x,top=layer->y<0?0:layer->y;
 int64_t right=(int64_t)layer->x+layer->w,bottom=(int64_t)layer->y+layer->h;
 if(right>output_w)right=output_w;if(bottom>output_h)bottom=output_h;
 uint64_t xstep=((uint64_t)layer->sw<<16)/layer->w;
 for(int64_t dy=top;dy<bottom;dy++) {
  uint64_t sy=((uint64_t)layer->sy+((uint64_t)(dy-layer->y)*layer->sh/layer->h))>>16;
  if(sy>=fb->h)sy=fb->h-1;
  uint64_t xfixed=((uint64_t)layer->sx<<16)+(uint64_t)(left-layer->x)*xstep;
  for(int64_t dx=left;dx<right;dx++) {
   uint64_t sx=xfixed>>32;xfixed+=xstep;
   if(sx>=fb->w)sx=fb->w-1;
   unsigned char *dest=c->pixels+((size_t)dy*output_w+(size_t)dx)*4;
   int r,g,b,a=255;
   if(rgb) {
    const unsigned char *pixel=src+sy*fb->pitches[0]+sx*4;
    if(fb->format==FOURCC('A','B','2','4') || fb->format==FOURCC('X','B','2','4'))
     {r=pixel[0];g=pixel[1];b=pixel[2];}
    else {r=pixel[2];g=pixel[1];b=pixel[0];}
    if(fb->format==FOURCC('A','B','2','4') || fb->format==FOURCC('A','R','2','4'))a=pixel[3];
   } else {
    int y=(int)src[sy*fb->pitches[0]+sx]-16;
    const unsigned char *chroma=uv+(sy/2)*fb->pitches[1]+(sx&~1u);
    int u=(int)chroma[0]-128,v=(int)chroma[1]-128;
    int cy=298*(y<0?0:y);
    r=clamp_color((cy+409*v+128)>>8);
    g=clamp_color((cy-100*u-208*v+128)>>8);
    b=clamp_color((cy+516*u+128)>>8);
   }
   if(a==255){dest[0]=(unsigned char)r;dest[1]=(unsigned char)g;dest[2]=(unsigned char)b;}
   else if(a) {
    /* Wayland ARGB buffers are premultiplied. */
    dest[0]=clamp_color(r+(dest[0]*(255-a)+127)/255);
    dest[1]=clamp_color(g+(dest[1]*(255-a)+127)/255);
    dest[2]=clamp_color(b+(dest[2]*(255-a)+127)/255);
   }
   dest[3]=255;
  }
 }
 if(synced){sync.flags=5;ioctl(mapping->fd,DMA_SYNC,&sync);}
 return 0;
}

int aix_capture_frame(Capture *c,int quality,unsigned char **output,unsigned long *length,uint32_t *width,uint32_t *height) {
 if(!c || c->fd<0 || !c->crtc)return -1;
 c->error[0]=0;*output=NULL;*length=0;
 Layer layers[MAX_LAYERS]={0};unsigned count=0;
 if(get_layers(c,layers,&count)<0)return -1;
 int base=-1;
 for(unsigned i=0;i<count;i++)if(rgb_format(layers[i].fb.format) &&
   (base<0 || (uint64_t)layers[i].w*layers[i].h>
              (uint64_t)layers[base].w*layers[base].h))base=(int)i;
 if(base<0 && count==1 && layers[0].fb.format==FOURCC('N','V','1','2'))base=0;
 if(base<0){snprintf(c->error,sizeof(c->error),"No RGB desktop layer to composite");goto failed;}
 uint32_t w=layers[base].fb.w,h=layers[base].fb.h;
 if(w>8192 || h>8192 || !w || !h){snprintf(c->error,sizeof(c->error),"Invalid desktop dimensions");goto failed;}
 uint32_t native_w=w,native_h=h,edge=w>h?w:h;
 if(c->max_size && edge>c->max_size) {
  w=(uint32_t)((uint64_t)w*c->max_size/edge);
  h=(uint32_t)((uint64_t)h*c->max_size/edge);
  if(!w)w=1;if(!h)h=1;
  for(unsigned i=0;i<count;i++) {
   layers[i].x=(int32_t)((int64_t)layers[i].x*w/native_w);
   layers[i].y=(int32_t)((int64_t)layers[i].y*h/native_h);
   layers[i].w=(uint32_t)((uint64_t)layers[i].w*w/native_w);
   layers[i].h=(uint32_t)((uint64_t)layers[i].h*h/native_h);
   if(!layers[i].w)layers[i].w=1;if(!layers[i].h)layers[i].h=1;
  }
 }
 size_t bytes=(size_t)w*h*4;
 if(bytes>c->capacity) {
  void *next=realloc(c->pixels,bytes);
  if(!next){snprintf(c->error,sizeof(c->error),"Capture allocation failed");goto failed;}
  c->pixels=next;c->capacity=bytes;
 }
 memset(c->pixels,0,bytes);
 if(composite_layer(c,&layers[base],w,h)<0)goto failed;
 /* The full-screen desktop is the base. Composite the remaining hardware
  * layers in KMS z-order, including decoder NV12 planes and RGB overlays. */
 unsigned used=1u<<(unsigned)base;
 for(unsigned n=1;n<count;n++) {
  int next=-1;
  for(unsigned i=0;i<count;i++)if(!(used&(1u<<i)) &&
     (next<0 || layers[i].z<layers[next].z ||
      (layers[i].z==layers[next].z &&
       layers[i].fb.format==FOURCC('N','V','1','2') &&
       layers[next].fb.format!=FOURCC('N','V','1','2'))))next=(int)i;
  if(next<0)break;
  used|=1u<<(unsigned)next;
  if(composite_layer(c,&layers[next],w,h)<0)goto failed;
 }
 for(unsigned i=0;i<count;i++)close_handles(c,&layers[i].fb);
 /* Unchanged scanout needs no second JPEG encode or USB transfer. Compare the
  * complete composited image, including video, rather than sampling pixels. */
 if(c->previous_size==bytes && c->previous_w==w && c->previous_h==h &&
    c->previous && !memcmp(c->previous,c->pixels,bytes)) {
  *width=w;*height=h;return 1;
 }
 struct jpeg_compress_struct jpeg={0};JError error;
 jpeg.err=jpeg_std_error(&error.base);error.base.error_exit=jpeg_failed;
 if(setjmp(error.jump)) {
  snprintf(c->error,sizeof(c->error),"JPEG: %s",error.message);
  jpeg_destroy_compress(&jpeg);free(*output);*output=NULL;return -1;
 }
 jpeg_create_compress(&jpeg);jpeg_mem_dest(&jpeg,output,length);
 jpeg.image_width=w;jpeg.image_height=h;jpeg.input_components=4;jpeg.in_color_space=JCS_EXT_RGBA;
 jpeg_set_defaults(&jpeg);jpeg_set_quality(&jpeg,quality,TRUE);
 jpeg.comp_info[0].h_samp_factor=1;jpeg.comp_info[0].v_samp_factor=1; /* crisp UI text, 4:4:4 */
 jpeg.dct_method=JDCT_FASTEST;jpeg_start_compress(&jpeg,TRUE);
 while(jpeg.next_scanline<jpeg.image_height) {
  JSAMPROW row=c->pixels+(size_t)jpeg.next_scanline*w*4;jpeg_write_scanlines(&jpeg,&row,1);
 }
 jpeg_finish_compress(&jpeg);jpeg_destroy_compress(&jpeg);
 if(c->previous_size!=bytes) {
  void *next=realloc(c->previous,bytes);
  if(next){c->previous=next;c->previous_size=bytes;}
 }
 if(c->previous && c->previous_size==bytes) {
  memcpy(c->previous,c->pixels,bytes);c->previous_w=w;c->previous_h=h;
 }
 *width=w;*height=h;return 0;
failed:
 for(unsigned i=0;i<count;i++)close_handles(c,&layers[i].fb);
 return -1;
}

void aix_capture_free(void *ptr) { free(ptr); }
