/* A player that does as muOS's Pickles: OpenGL on its own thread while the core runs on another (THREADED=1), and the whole core,
 * link part and emulator. argv: core, game, frames. tools/t_gl_threads.sh */
#define _GNU_SOURCE
#include <EGL/egl.h>
#include <GLES3/gl3.h>
#include <dlfcn.h>
#include <pthread.h>
#include <stdarg.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>
#include "libretro.h"
static const char*sysd;static int threaded,both;static long n,shown;
static void lg(enum retro_log_level l,const char*f,...){va_list a;va_start(a,f);vprintf(f,a);va_end(a);fflush(stdout);}
static bool ev(unsigned c,void*d){switch(c){case RETRO_ENVIRONMENT_GET_LOG_INTERFACE:((struct retro_log_callback*)d)->log=lg;return 1;
case RETRO_ENVIRONMENT_GET_SYSTEM_DIRECTORY:case RETRO_ENVIRONMENT_GET_SAVE_DIRECTORY:*(const char**)d=sysd;return 1;
case RETRO_ENVIRONMENT_SET_PIXEL_FORMAT:case RETRO_ENVIRONMENT_SET_GEOMETRY:case RETRO_ENVIRONMENT_SET_SYSTEM_AV_INFO:return 1;
case RETRO_ENVIRONMENT_GET_CAN_DUPE:*(bool*)d=1;return 1;
case RETRO_ENVIRONMENT_GET_VARIABLE:{struct retro_variable*v=d;int i;extern char**environ;for(i=0;environ[i];i++)if(!strncmp(environ[i],"O_",2)){char*e=strchr(environ[i],'=');if((size_t)(e-environ[i]-2)==strlen(v->key)&&!strncmp(environ[i]+2,v->key,strlen(v->key))){v->value=e+1;return 1;}}return 0;}
case RETRO_ENVIRONMENT_GET_VARIABLE_UPDATE:*(bool*)d=0;return 1;}return 0;}
static unsigned char*pic;static unsigned pw,ph;
static void vid(const void*d,unsigned w,unsigned h,size_t p){unsigned y;if(!d||d==(void*)-1)return;shown++;pw=w;ph=h;for(y=0;y<h;y++)memcpy(pic+y*w*4,(char*)d+y*p,w*4);}
static void as(int16_t a,int16_t b){}static size_t ab(const int16_t*d,size_t f){return f;}static void ip(void){}static int16_t is(unsigned a,unsigned b,unsigned c,unsigned d){return 0;}
static pthread_barrier_t A,Z;static int stop;static void(*run)(void);
static void*wk(void*x){for(;;){pthread_barrier_wait(&A);if(stop)return 0;run();pthread_barrier_wait(&Z);}}
int main(int c,char**v){void*h;struct retro_game_info g={0};pthread_t t;long fr=atol(v[3]);EGLDisplay d;EGLConfig cf;EGLContext x;EGLSurface s;EGLint k;GLuint tex,fbo;
sysd=getenv("SYSD");threaded=!!getenv("THREADED");pic=malloc(4096*2048*4);
static const EGLint ca[]={EGL_RENDERABLE_TYPE,EGL_OPENGL_ES2_BIT,EGL_SURFACE_TYPE,EGL_PBUFFER_BIT,EGL_RED_SIZE,8,EGL_GREEN_SIZE,8,EGL_BLUE_SIZE,8,EGL_NONE},pa[]={EGL_WIDTH,640,EGL_HEIGHT,480,EGL_NONE},xa[]={EGL_CONTEXT_CLIENT_VERSION,2,EGL_NONE};
d=eglGetDisplay(EGL_DEFAULT_DISPLAY);eglInitialize(d,0,0);eglBindAPI(EGL_OPENGL_ES_API);eglChooseConfig(d,ca,&cf,1,&k);x=eglCreateContext(d,cf,0,xa);s=eglCreatePbufferSurface(d,cf,pa);printf("frontend GL %d %s\n",eglMakeCurrent(d,s,s,x),glGetString(GL_VERSION));
glGenTextures(1,&tex);glBindTexture(GL_TEXTURE_2D,tex);
h=dlopen(v[1],RTLD_LAZY);if(!h){puts(dlerror());return 1;}
#define S(n) __typeof__(&retro_##n) r_##n=dlsym(h,"retro_"#n);
S(set_environment)S(set_video_refresh)S(set_audio_sample)S(set_audio_sample_batch)S(set_input_poll)S(set_input_state)S(init)S(load_game)S(run)S(unload_game)S(deinit)S(get_system_av_info)S(serialize_size)S(serialize)
r_set_environment(ev);r_set_video_refresh(vid);r_set_audio_sample(as);r_set_audio_sample_batch(ab);r_set_input_poll(ip);r_set_input_state(is);r_init();g.path=v[2];if(!r_load_game(&g)){puts("load failed");return 2;}
struct retro_system_av_info av;r_get_system_av_info(&av);run=r_run;
if(threaded){pthread_barrier_init(&A,0,2);pthread_barrier_init(&Z,0,2);pthread_create(&t,0,wk,0);}
for(n=0;n<fr;n++){if(threaded&&n>2){pthread_barrier_wait(&A);}else r_run();
 if(pw){glTexImage2D(GL_TEXTURE_2D,0,GL_RGBA,pw,ph,0,GL_RGBA,GL_UNSIGNED_BYTE,pic);glClearColor(0,0,0,1);glClear(GL_COLOR_BUFFER_BIT);glFinish();}
 if(threaded&&n>2)pthread_barrier_wait(&Z);}
if(threaded){stop=1;pthread_barrier_wait(&A);pthread_join(t,0);}
printf("END frames %ld shown %ld glerr %#x\n",n,shown,glGetError());fflush(stdout);r_unload_game();r_deinit();puts("CLEAN");fflush(stdout);_exit(0);}
