/* OpenGL ES on a context of our own. Part of ptvk.c (PTVK_GL).
 *
 * In the frontend's context the emulator can only be on the frontend's thread, each picture is waited for before the next
 * frame begins, and there are frontends without OpenGL. On ours it is as with Vulkan: the GPU draws one picture while the
 * emulator makes the next, frames may be made ahead, and any frontend gets an ordinary XRGB8888 picture.
 *
 * The emulator draws into `fbo` as it would into the frontend's. A compute shader writes the picture into a buffer, the right
 * way up and in the frontend's order of colours, and the buffer is looked at once its fence says so. Not glReadPixels into
 * a buffer: Mali's driver waits there for the GPU to draw the whole picture, and then again at the next framebuffer, so
 * that the emulator and the GPU took turns. Without compute shaders (OpenGL ES 3.0) a last pass turns the picture over,
 * and it is read when it is there.
 * Our context is current only while the emulator runs: every call of the frontend's finds its own (gl_out, gl_in). */
#include <EGL/egl.h>
#include <EGL/eglext.h>
#include <GLES3/gl31.h>
#include <fcntl.h>
#include <sys/ioctl.h>

#define KEPT_FILE "opengl-" SHORT ".bin"
#define GL_PICS 3	/* on screen, on its way, being drawn */
#define EFN(X) X(eglGetProcAddress) X(eglGetDisplay) X(eglInitialize) X(eglBindAPI) X(eglQueryAPI) X(eglChooseConfig) X(eglCreateContext) \
	X(eglDestroyContext) X(eglCreatePbufferSurface) X(eglDestroySurface) X(eglMakeCurrent) X(eglGetCurrentDisplay) \
	X(eglGetCurrentContext) X(eglGetCurrentSurface) X(eglQueryString) X(eglGetError)
#define GFN(X) X(glGetString) X(glGetError) X(glGenFramebuffers) X(glDeleteFramebuffers) X(glBindFramebuffer) X(glFramebufferTexture2D) \
	X(glFramebufferRenderbuffer) X(glCheckFramebufferStatus) X(glGenTextures) X(glDeleteTextures) X(glBindTexture) X(glActiveTexture) \
	X(glTexParameteri) X(glTexStorage2D) X(glGenRenderbuffers) X(glDeleteRenderbuffers) X(glBindRenderbuffer) X(glRenderbufferStorage) \
	X(glGenBuffers) X(glDeleteBuffers) X(glBindBuffer) X(glBufferData) X(glMapBufferRange) X(glUnmapBuffer) X(glFenceSync) X(glDeleteSync) \
	X(glClientWaitSync) X(glFlush) X(glReadPixels) X(glPixelStorei) X(glCreateShader) X(glShaderSource) X(glCompileShader) \
	X(glCreateProgram) X(glAttachShader) X(glLinkProgram) X(glGetProgramiv) X(glDeleteShader) X(glDeleteProgram) X(glUseProgram) \
	X(glGetUniformLocation) X(glUniform1i) X(glUniform2i) X(glGenVertexArrays) X(glDeleteVertexArrays) X(glBindVertexArray) X(glBindSampler) \
	X(glDrawArrays) X(glViewport) X(glDisable) X(glColorMask) X(glClear) X(glClearColor) X(glInvalidateFramebuffer)
/* (OpenGL ES 3.1) */
#define CFN(X) X(glDispatchCompute) X(glMemoryBarrier) X(glBindBufferBase) X(glCopyBufferSubData) X(glGetIntegerv) X(glProgramBinary) X(glGetProgramBinary) X(glUniform4i) X(glUniform4iv)
static struct {
#define X(n) __typeof__(&n) n;
	EFN(X) GFN(X) CFN(X)
#undef X
} gl;
struct pic {
	GLuint tex, fbo, buf;
	GLsync fence;
	void *map, *mem;	/* mem: without compute shaders */
	unsigned w, h;		/* what there is room for */
	unsigned pw, ph;	/* what is in it */
	bool frame;
	double done_at;
};
static struct {
	void *egl, *es;
	EGLDisplay dpy;
	EGLConfig config;
	EGLContext ctx;
	EGLSurface surface;	/* where it cannot do without */
	unsigned version;	/* 30, 31, 32 */
	GLuint fbo, tex, depth, program, vao;
	GLint flip;
	bool compute;
	GLint view, active;	/* (uniforms) */
	GLuint mid;		/* where the shader writes */
	size_t mid_size;
	unsigned checked;	/* pictures timed (gl_memory_check) */
	double rate;
	bool slow_memory;	/* no compute shader for this driver */
	struct { GLuint tex; int32_t view[4], active[4]; } from;	/* this picture is there, not in `tex` */
	unsigned w, h, want_w, want_h;
	struct pic p[GL_PICS];
	unsigned cur;
	unsigned in;		/* times entered */
	struct { EGLenum api; EGLDisplay dpy; EGLContext ctx; EGLSurface draw, read; } was;	/* the frontend's */
	unsigned lose;
	int gbm_fd;
} GX = { .gbm_fd = -1 };

static void *gl_proc(const char *n)
{
	void *p = dlsym(getenv("PTVK_TEST_PRELOAD") ? RTLD_DEFAULT : GX.es ? GX.es : GX.egl, n);	/* (tests put a function of theirs in front) */
	return p ? p : gl.eglGetProcAddress ? (void *)gl.eglGetProcAddress(n) : NULL;
}
static bool gl_libraries(void)
{
	if (!GX.egl && !(GX.egl = dlopen("libEGL.so.1", RTLD_NOW | RTLD_GLOBAL)) && !(GX.egl = dlopen("libEGL.so", RTLD_NOW | RTLD_GLOBAL)))
		return false;
	if (!GX.es && !(GX.es = dlopen("libGLESv2.so.2", RTLD_NOW | RTLD_GLOBAL)))
		GX.es = dlopen("libGLESv2.so", RTLD_NOW | RTLD_GLOBAL);
#define X(n) if (!(gl.n = (__typeof__(gl.n))dlsym(GX.egl, #n))) { say("no " #n); return false; }
	EFN(X)
#undef X
	return true;
}
static bool has_word(const char *list, const char *w)
{
	size_t n = strlen(w);
	for (; list && (list = strstr(list, w)); list += n)
		if (list[n] == ' ' || !list[n])
			return true;
	return false;
}
static bool gl_current(bool ours)
{
	if (!ours)
		return gl.eglMakeCurrent(GX.dpy, EGL_NO_SURFACE, EGL_NO_SURFACE, EGL_NO_CONTEXT);
	gl.eglBindAPI(EGL_OPENGL_ES_API);
	return gl.eglMakeCurrent(GX.dpy, GX.surface, GX.surface, GX.ctx);
}
static void gl_note(void)
{
	GX.was.api = gl.eglQueryAPI();
	GX.was.dpy = gl.eglGetCurrentDisplay();
	GX.was.ctx = gl.eglGetCurrentContext();
	GX.was.draw = gl.eglGetCurrentSurface(EGL_DRAW);
	GX.was.read = gl.eglGetCurrentSurface(EGL_READ);
}
static void gl_back(void)
{
	if (GX.was.ctx != EGL_NO_CONTEXT) {
		gl.eglBindAPI(GX.was.api);
		gl.eglMakeCurrent(GX.was.dpy, GX.was.draw, GX.was.read, GX.was.ctx);
	} else {
		gl_current(false);
		gl.eglBindAPI(GX.was.api);
	}
}
/* a context on this display; the one that is current is left as it was */
static bool gl_context_on(EGLDisplay d, const char *what)
{
	static const EGLint sizes[2] = { EGL_PBUFFER_BIT, 0 };
	static const EGLint one[] = { EGL_WIDTH, 1, EGL_HEIGHT, 1, EGL_NONE };
	EGLint major, minor, n;
	int k, v;
	bool ok = false;
	if (d == EGL_NO_DISPLAY || !gl.eglInitialize(d, &major, &minor))
		return false;
	GX.dpy = d;
	gl_note();
	gl.eglBindAPI(EGL_OPENGL_ES_API);
	bool no_surface = has_word(gl.eglQueryString(d, EGL_EXTENSIONS), "EGL_KHR_surfaceless_context");
	for (k = no_surface ? 1 : 0; k >= 0 && !ok; k--) {
		const EGLint ca[] = { EGL_RENDERABLE_TYPE, EGL_OPENGL_ES3_BIT_KHR, EGL_SURFACE_TYPE, sizes[k], EGL_RED_SIZE, 8,
			EGL_GREEN_SIZE, 8, EGL_BLUE_SIZE, 8, EGL_NONE };
		if (!gl.eglChooseConfig(d, ca, &GX.config, 1, &n) || n < 1)
			continue;
		GX.surface = k ? EGL_NO_SURFACE : gl.eglCreatePbufferSurface(d, GX.config, one);
		if (!k && GX.surface == EGL_NO_SURFACE)
			continue;
		for (v = 2; v >= 0 && !ok; v--) {
			const EGLint va[] = { EGL_CONTEXT_MAJOR_VERSION_KHR, 3, EGL_CONTEXT_MINOR_VERSION_KHR, v, EGL_NONE };
			const EGLint plain[] = { EGL_CONTEXT_CLIENT_VERSION, 3, EGL_NONE };
			GX.ctx = gl.eglCreateContext(d, GX.config, EGL_NO_CONTEXT, v ? va : plain);
			if (GX.ctx == EGL_NO_CONTEXT)
				continue;
			if ((ok = gl_current(true))) {
				const char *s;
				int have = v;
#define X(n) if (!(gl.n = (__typeof__(gl.n))gl_proc(#n))) { say("no " #n); ok = false; }
				GFN(X)
#undef X
				s = ok ? (const char *)gl.glGetString(GL_VERSION) : NULL;
				if (!s || sscanf(s, "OpenGL ES 3.%d", &have) != 1)
					ok = ok && s;
				GX.version = 30 + have;
				if (ok && (s = (const char *)gl.glGetString(GL_RENDERER)))
					snprintf(driver.gpu, sizeof driver.gpu, "%s", s);
				gl_back();
			}
			if (!ok) {
				gl.eglDestroyContext(d, GX.ctx);
				GX.ctx = EGL_NO_CONTEXT;
			}
		}
		if (!ok && GX.surface != EGL_NO_SURFACE) {
			gl.eglDestroySurface(d, GX.surface);
			GX.surface = EGL_NO_SURFACE;
		}
	}
	gl.eglBindAPI(GX.was.api);
	if (ok)
		say("%s, OpenGL ES 3.%u, a context of our own (%s%s)", driver.gpu, GX.version % 10, what, GX.surface == EGL_NO_SURFACE ? "" : ", pbuffer");
	return ok;
}
static EGLDisplay gl_gbm(const char *node, PFNEGLGETPLATFORMDISPLAYEXTPROC get)
{
	static void *(*create)(int);
	static void *dev;
	void *lib;
	if (!create && (lib = dlopen("libgbm.so.1", RTLD_NOW | RTLD_GLOBAL)))
		create = (void *(*)(int))dlsym(lib, "gbm_create_device");
	if (!create || dev || GX.gbm_fd >= 0)	/* kept for good, as its display is */
		return dev ? get(EGL_PLATFORM_GBM_KHR, dev, NULL) : EGL_NO_DISPLAY;
	if ((GX.gbm_fd = open(node, O_RDWR | O_CLOEXEC)) < 0)
		return EGL_NO_DISPLAY;
	ioctl(GX.gbm_fd, _IO('d', 0x1f), 0);	/* DROP_MASTER: the screen is the frontend's */
	if (!(dev = create(GX.gbm_fd))) {
		close(GX.gbm_fd);
		GX.gbm_fd = -1;
		return EGL_NO_DISPLAY;
	}
	return get(EGL_PLATFORM_GBM_KHR, dev, NULL);
}
static bool gl_open(void)
{
	const char *client;
	PFNEGLGETPLATFORMDISPLAYEXTPROC get;
	EGLDisplay d;
	if (GX.ctx != EGL_NO_CONTEXT)
		return true;
	if (!gl_libraries())
		return false;
	client = gl.eglQueryString(EGL_NO_DISPLAY, EGL_EXTENSIONS);
	get = (PFNEGLGETPLATFORMDISPLAYEXTPROC)gl.eglGetProcAddress("eglGetPlatformDisplayEXT");
	/* one that nobody else has, then the frontend's, then whatever there is */
	if (get && has_word(client, "EGL_MESA_platform_surfaceless") &&
	    gl_context_on(get(EGL_PLATFORM_SURFACELESS_MESA, EGL_DEFAULT_DISPLAY, NULL), "surfaceless"))
		return true;
	if ((d = gl.eglGetCurrentDisplay()) != EGL_NO_DISPLAY && gl_context_on(d, "the frontend's display"))
		return true;
	if (gl_context_on(gl.eglGetDisplay(EGL_DEFAULT_DISPLAY), "default display"))
		return true;
	return get && (gl_context_on(gl_gbm("/dev/dri/renderD128", get), "gbm") || gl_context_on(gl_gbm("/dev/dri/card0", get), "gbm"));
}

static GLuint gl_linked(const char *const *src, const GLenum *kind, int n)
{
	GLuint p = gl.glCreateProgram();
	GLint ok = 0;
	int i;
	for (i = 0; i < n; i++) {
		GLuint s = gl.glCreateShader(kind[i]);
		gl.glShaderSource(s, 1, &src[i], NULL);
		gl.glCompileShader(s);
		gl.glAttachShader(p, s);
		gl.glDeleteShader(s);
	}
	gl.glLinkProgram(p);
	gl.glGetProgramiv(p, GL_LINK_STATUS, &ok);
	if (!ok) {
		gl.glDeleteProgram(p);
		return 0;
	}
	return p;
}
/* A linked program, kept from one start to the next: Mali's compiler takes half a second to get going, and with this one
 * kept there is nothing left for it to do */
static void gl_kept_key(char *key, size_t n, const char *src)
{
	const char *v = (const char *)gl.glGetString(GL_VERSION);
	unsigned h = 2166136261u;
	for (; *src; src++)
		h = (h ^ (unsigned char)*src) * 16777619u;
	snprintf(key, n, "%s | %s | %08x\n", driver.gpu, v ? v : "", h);
}
static GLuint gl_kept(const char *src)
{
	char path[1024], key[512], had[512];
	GLint ok = 0, formats = 0;
	GLuint p = 0;
	unsigned head[2];
	void *data = NULL;
	FILE *f;
	gl.glGetIntegerv(GL_NUM_PROGRAM_BINARY_FORMATS, &formats);
	if (formats < 1 || !our_file(path, sizeof path, KEPT_FILE) || !(f = fopen(path, "rb")))
		return 0;
	gl_kept_key(key, sizeof key, src);
	if (fgets(had, sizeof had, f) && !strcmp(had, key) && fread(head, sizeof head, 1, f) == 1 && head[1] && head[1] < 1 << 20 &&
	    (data = malloc(head[1])) && fread(data, head[1], 1, f) == 1) {
		p = gl.glCreateProgram();
		gl.glProgramBinary(p, head[0], data, (GLsizei)head[1]);
		gl.glGetProgramiv(p, GL_LINK_STATUS, &ok);
		if (!ok) {
			gl.glDeleteProgram(p);
			p = 0;
		}
	}
	free(data);
	fclose(f);
	return p;
}
static void gl_keep(GLuint p, const char *src)
{
	char path[1024], tmp[1032], key[512];
	GLint size = 0, formats = 0;
	GLenum format = 0;
	unsigned head[2];
	void *data;
	bool ok;
	FILE *f;
	gl.glGetIntegerv(GL_NUM_PROGRAM_BINARY_FORMATS, &formats);
	if (formats < 1 || !our_file(path, sizeof path, KEPT_FILE))
		return;
	gl.glGetProgramiv(p, GL_PROGRAM_BINARY_LENGTH, &size);
	if (size < 1 || !(data = malloc((size_t)size)))
		return;
	gl.glGetProgramBinary(p, size, &size, &format, data);
	sprintf(tmp, "%s.new", path);
	if (gl.glGetError() == GL_NO_ERROR && size > 0 && (f = fopen(tmp, "wb"))) {
		gl_kept_key(key, sizeof key, src);
		head[0] = format;
		head[1] = (unsigned)size;
		ok = fputs(key, f) >= 0 && fwrite(head, sizeof head, 1, f) == 1 && fwrite(data, (size_t)size, 1, f) == 1;
		ok = !fclose(f) && ok;
		if (!ok || rename(tmp, path))
			unlink(tmp);
	}
	free(data);
}
static GLuint gl_compute(void)
{
	static const char *const src =
		"#version 310 es\nprecision highp float;\nprecision highp int;\nlayout(local_size_x = 8, local_size_y = 8) in;\n"
		"uniform highp sampler2D s;\nuniform ivec2 size;\nuniform ivec4 view, active_;\nlayout(std430, binding = 0) writeonly buffer B { uint o[]; };\n"
		"void main() { ivec2 p = ivec2(gl_GlobalInvocationID.xy); if (p.x >= size.x || p.y >= size.y) return;\n"
		"ivec2 a = p - active_.xy; vec3 c = vec3(0.0);\n"
		"if (a.x >= 0 && a.y >= 0 && a.x < active_.z && a.y < active_.w) {\n"
		/* (the same size, as nearly always: whole numbers; else the nearest) */
		"  ivec2 w = abs(view.zw), t = w == active_.zw ? a : ivec2((vec2(a) + 0.5) * vec2(w) / vec2(active_.zw));\n"
		"  t = mix(t, -1 - t, lessThan(view.zw, ivec2(0))) + view.xy;\n"
		"  c = texelFetch(s, t, 0).bgr; }\n"
		"o[p.y * size.x + p.x] = packUnorm4x8(vec4(c, 1.0)); }\n";
	static const GLenum kind = GL_COMPUTE_SHADER;
	const char *test = getenv("PTVK_TEST_COMPUTE");
	GLint blocks = 0;
	GLuint p;
	if (GX.version < 31 || GX.slow_memory || (test && *test == '0'))
		return 0;
#define X(n) if (!(gl.n = (__typeof__(gl.n))gl_proc(#n))) return 0;
	CFN(X)
#undef X
	gl.glGetIntegerv(GL_MAX_COMPUTE_SHADER_STORAGE_BLOCKS, &blocks);
	p = blocks > 0 ? gl_kept(src) : 0;
	if (!p && blocks > 0 && (p = gl_linked(&src, &kind, 1)))
		gl_keep(p, src);
	while (gl.glGetError() != GL_NO_ERROR)
		;
	return p;
}
static GLuint gl_program(void)
{
	static const char *const src[2] = {
		"#version 300 es\nvoid main() { vec2 p = vec2(float((gl_VertexID << 1) & 2), float(gl_VertexID & 2)); gl_Position = vec4(p * 2.0 - 1.0, 0.0, 1.0); }\n",
		"#version 300 es\nprecision highp float;\nprecision highp int;\nuniform highp sampler2D s;\nuniform int top;\nout vec4 c;\n"
		"void main() { c = vec4(texelFetch(s, ivec2(int(gl_FragCoord.x), top - int(gl_FragCoord.y)), 0).bgr, 1.0); }\n" };
	static const GLenum kinds[2] = { GL_VERTEX_SHADER, GL_FRAGMENT_SHADER };
	GLuint p = gl_compute();
	GX.compute = p != 0;
	if (!p && !(p = gl_linked(src, kinds, 2)))
		return 0;
	gl.glUseProgram(p);
	gl.glUniform1i(gl.glGetUniformLocation(p, "s"), 0);
	GX.flip = gl.glGetUniformLocation(p, GX.compute ? "size" : "top");
	if (GX.compute) {
		GX.view = gl.glGetUniformLocation(p, "view");
		GX.active = gl.glGetUniformLocation(p, "active_");
	}
	gl.glUseProgram(0);
	return p;
}
static GLuint gl_texture(unsigned w, unsigned h)
{
	GLuint t;
	gl.glActiveTexture(GL_TEXTURE0);
	gl.glGenTextures(1, &t);
	gl.glBindTexture(GL_TEXTURE_2D, t);
	gl.glTexStorage2D(GL_TEXTURE_2D, 1, GL_RGBA8, (GLsizei)w, (GLsizei)h);
	gl.glTexParameteri(GL_TEXTURE_2D, GL_TEXTURE_MIN_FILTER, GL_NEAREST);
	gl.glTexParameteri(GL_TEXTURE_2D, GL_TEXTURE_MAG_FILTER, GL_NEAREST);
	gl.glTexParameteri(GL_TEXTURE_2D, GL_TEXTURE_WRAP_S, GL_CLAMP_TO_EDGE);
	gl.glTexParameteri(GL_TEXTURE_2D, GL_TEXTURE_WRAP_T, GL_CLAMP_TO_EDGE);
	gl.glBindTexture(GL_TEXTURE_2D, 0);
	return t;
}
/* what the emulator draws into, as large as it has said that it may need */
static bool gl_target(void)
{
	if (GX.fbo && GX.w >= GX.want_w && GX.h >= GX.want_h)
		return true;
	if (GX.want_w > GX.w) GX.w = GX.want_w;
	if (GX.want_h > GX.h) GX.h = GX.want_h;
	if (!GX.fbo)
		gl.glGenFramebuffers(1, &GX.fbo);
	if (GX.tex) gl.glDeleteTextures(1, &GX.tex);
	if (GX.depth) gl.glDeleteRenderbuffers(1, &GX.depth);
	GX.depth = 0;
	GX.tex = gl_texture(GX.w, GX.h);
	gl.glBindFramebuffer(GL_FRAMEBUFFER, GX.fbo);
	gl.glFramebufferTexture2D(GL_FRAMEBUFFER, GL_COLOR_ATTACHMENT0, GL_TEXTURE_2D, GX.tex, 0);
	if (hw.depth) {
		gl.glGenRenderbuffers(1, &GX.depth);
		gl.glBindRenderbuffer(GL_RENDERBUFFER, GX.depth);
		gl.glRenderbufferStorage(GL_RENDERBUFFER, GL_DEPTH24_STENCIL8, (GLsizei)GX.w, (GLsizei)GX.h);
		gl.glBindRenderbuffer(GL_RENDERBUFFER, 0);
		gl.glFramebufferRenderbuffer(GL_FRAMEBUFFER, GL_DEPTH_STENCIL_ATTACHMENT, GL_RENDERBUFFER, GX.depth);
	}
	return gl.glCheckFramebufferStatus(GL_FRAMEBUFFER) == GL_FRAMEBUFFER_COMPLETE;
}
/* the emulator asks for it at each picture; what is bound stays bound but when it has to grow */
static uintptr_t gl_framebuffer(void)
{
	gl_target();
	return GX.fbo;
}
static void gl_sizes(const struct retro_game_geometry *g)
{
	unsigned w = g->max_width > g->base_width ? g->max_width : g->base_width, h = g->max_height > g->base_height ? g->max_height : g->base_height;
	if (w > GX.want_w) GX.want_w = w;
	if (h > GX.want_h) GX.want_h = h;
}
static void gl_wait(struct pic *s)
{
	double from = now_ms();
	GLenum r = GL_ALREADY_SIGNALED;
	if (!s->fence)
		return;
	while ((r = gl.glClientWaitSync(s->fence, GL_SYNC_FLUSH_COMMANDS_BIT, 100000000ull)) == GL_TIMEOUT_EXPIRED && now_ms() - from < 5000)
		;
	while (now_ms() < s->done_at)
		usleep(200);
	if (M.on)
		M.gpu += now_ms() - from;
	gl.glDeleteSync(s->fence);
	s->fence = NULL;
	if ((r == GL_TIMEOUT_EXPIRED || r == GL_WAIT_FAILED) && !V.lost) {
		V.lost = true;
		tell(WHAT ": the GPU stopped answering. Save if you can and start the game again");
	}
}
static bool gl_ready(struct pic *s)
{
	return !s->fence || (gl.glClientWaitSync(s->fence, 0, 0) != GL_TIMEOUT_EXPIRED && now_ms() >= s->done_at);
}
static void gl_unmap(struct pic *s)
{
	if (!s->map)
		return;
	gl.glBindBuffer(GL_PIXEL_PACK_BUFFER, s->buf);
	gl.glUnmapBuffer(GL_PIXEL_PACK_BUFFER);
	gl.glBindBuffer(GL_PIXEL_PACK_BUFFER, 0);
	s->map = NULL;
}
static void gl_free(struct pic *s)
{
	gl_unmap(s);
	if (s->fence) gl.glDeleteSync(s->fence);
	if (s->fbo) gl.glDeleteFramebuffers(1, &s->fbo);
	if (s->tex) gl.glDeleteTextures(1, &s->tex);
	if (s->buf) gl.glDeleteBuffers(1, &s->buf);
	free(s->mem);
	memset(s, 0, sizeof *s);
}
/* the picture is turned over, and on its way to memory */
static bool gl_take(struct pic *s, unsigned w, unsigned h)
{
	static const GLenum color = GL_COLOR_ATTACHMENT0, rest = GL_DEPTH_STENCIL_ATTACHMENT;
	double t;
	bool ok;
	gl_wait(s);
	gl_unmap(s);
	if (V.lost)
		return false;
	gl.glBindVertexArray(0);
	if (s->w != w || s->h != h) {
		gl_free(s);
		if (GX.compute) {
			gl.glGenBuffers(1, &s->buf);
			gl.glBindBuffer(GL_PIXEL_PACK_BUFFER, s->buf);
			gl.glBufferData(GL_PIXEL_PACK_BUFFER, (GLsizeiptr)w * (h + 1) * 4, NULL, GL_DYNAMIC_DRAW);	/* (see GX.mid; one row more: a frontend may copy whole rows of a picture whose left edge is cut) */
			gl.glBindBuffer(GL_PIXEL_PACK_BUFFER, 0);
			s->w = w;
			s->h = h;
		}
	}
	if (!GX.compute && !s->tex) {
		if (!(s->mem = malloc((size_t)w * (h + 1) * 4)))
			return false;
		s->tex = gl_texture(w, h);
		gl.glGenFramebuffers(1, &s->fbo);
		gl.glBindFramebuffer(GL_FRAMEBUFFER, s->fbo);
		gl.glFramebufferTexture2D(GL_FRAMEBUFFER, GL_COLOR_ATTACHMENT0, GL_TEXTURE_2D, s->tex, 0);
		s->w = w;
		s->h = h;
	}
	if (GX.depth) {		/* nobody reads it again: a tile GPU need not write it to memory */
		gl.glBindFramebuffer(GL_FRAMEBUFFER, GX.fbo);
		gl.glInvalidateFramebuffer(GL_FRAMEBUFFER, 1, &rest);
	}
	if (GX.compute) {
		t = M.on ? now_ms() : 0;
		gl.glUseProgram(GX.program);
		gl.glUniform2i(GX.flip, (GLint)w, (GLint)h);
		if (GX.from.tex) {
			gl.glUniform4iv(GX.view, 1, GX.from.view);
			gl.glUniform4iv(GX.active, 1, GX.from.active);
		} else {
			gl.glUniform4i(GX.view, 0, (GLint)h, (GLint)w, -(GLint)h);
			gl.glUniform4i(GX.active, 0, 0, (GLint)w, (GLint)h);
		}
		gl.glActiveTexture(GL_TEXTURE0);
		gl.glBindTexture(GL_TEXTURE_2D, GX.from.tex ? GX.from.tex : GX.tex);
		gl.glBindSampler(0, 0);
		/* Mali's driver moves every buffer a shader writes to memory the processor does not cache: the frontend took 45 ms to
		   read one picture. So the shader writes GX.mid, and the GPU copies it to a buffer no shader sees. Of all the usages
		   only GL_DYNAMIC_DRAW gives that one cached memory. */
		if (GX.mid_size < (size_t)w * h * 4) {
			if (!GX.mid)
				gl.glGenBuffers(1, &GX.mid);
			GX.mid_size = (size_t)w * h * 4;
			gl.glBindBuffer(GL_COPY_READ_BUFFER, GX.mid);
			gl.glBufferData(GL_COPY_READ_BUFFER, (GLsizeiptr)GX.mid_size, NULL, GL_DYNAMIC_COPY);
		}
		gl.glBindBufferBase(GL_SHADER_STORAGE_BUFFER, 0, GX.mid);
		gl.glDispatchCompute((w + 7) / 8, (h + 7) / 8, 1);
		gl.glMemoryBarrier(GL_BUFFER_UPDATE_BARRIER_BIT);
		gl.glBindBufferBase(GL_SHADER_STORAGE_BUFFER, 0, 0);
		gl.glBindBuffer(GL_SHADER_STORAGE_BUFFER, 0);
		gl.glBindBuffer(GL_COPY_READ_BUFFER, GX.mid);
		gl.glBindBuffer(GL_COPY_WRITE_BUFFER, s->buf);
		gl.glCopyBufferSubData(GL_COPY_READ_BUFFER, GL_COPY_WRITE_BUFFER, 0, 0, (GLsizeiptr)w * h * 4);
		gl.glBindBuffer(GL_COPY_READ_BUFFER, 0);
		gl.glBindBuffer(GL_COPY_WRITE_BUFFER, 0);
		if (M.on)
			M.copy += now_ms() - t;
		goto drawn;
	}
	gl.glBindFramebuffer(GL_FRAMEBUFFER, s->fbo);
	gl.glInvalidateFramebuffer(GL_FRAMEBUFFER, 1, &color);	/* all of it is drawn: what it had need not be read */
	gl.glDisable(GL_SCISSOR_TEST);
	gl.glDisable(GL_BLEND);
	gl.glDisable(GL_CULL_FACE);
	gl.glDisable(GL_DEPTH_TEST);
	gl.glDisable(GL_STENCIL_TEST);
	gl.glDisable(GL_DITHER);
	gl.glDisable(GL_RASTERIZER_DISCARD);
	gl.glColorMask(1, 1, 1, 1);
	gl.glViewport(0, 0, (GLsizei)w, (GLsizei)h);
	gl.glUseProgram(GX.program);
	gl.glUniform1i(GX.flip, (GLint)h - 1);
	gl.glBindVertexArray(GX.vao);
	gl.glActiveTexture(GL_TEXTURE0);
	gl.glBindTexture(GL_TEXTURE_2D, GX.tex);
	gl.glBindSampler(0, 0);
	gl.glDrawArrays(GL_TRIANGLES, 0, 3);
drawn:
	s->fence = gl.glFenceSync(GL_SYNC_GPU_COMMANDS_COMPLETE, 0);
	gl.glFlush();
	ok = s->fence != NULL;
	gl.glBindTexture(GL_TEXTURE_2D, 0);
	gl.glBindVertexArray(0);
	gl.glUseProgram(0);
	gl.glBindFramebuffer(GL_FRAMEBUFFER, GX.fbo);
	s->pw = w;
	s->ph = h;
	return ok;
}
#if defined(PTVK_SYS_PSX)
extern bool (*pt_gl_picture)(unsigned texture, const int32_t view[4], const int32_t active[4], unsigned width, unsigned height);
#endif
static void show(const void *data, unsigned w, unsigned h, size_t pitch);
/* A driver that gives us slow memory all the same: the first pictures are timed, and it gets the other way (see GX.slow_memory). */
static void gl_memory_check(struct pic *s)
{
	const size_t n = (size_t)s->pw * s->ph * 4 < 262144 ? (size_t)s->pw * s->ph * 4 / 8 : 262144 / 8;
	const volatile uint64_t *m = (const volatile uint64_t *)s->map;
	const char *test = getenv("PTVK_TEST_MEMORY");
	double t, rate;
	size_t i;
	if (!GX.compute || !m || GX.checked >= 4 || n < 1024)
		return;
	t = now_ms();
	for (i = 0; i + 8 <= n; i += 8)
		(void)(m[i] + m[i + 1] + m[i + 2] + m[i + 3] + m[i + 4] + m[i + 5] + m[i + 6] + m[i + 7]);
	t = now_ms() - t;
	rate = (double)n * 8 / 1048.576 / (t > 1e-4 ? t : 1e-4);	/* MB a second; cached memory of an RK3326 gives over 1000 */
	if (test)
		rate = atof(test);
	if (rate > GX.rate)
		GX.rate = rate;
	if (++GX.checked < 4)
		return;
	say("pictures are read at %.0f MB a second", GX.rate);
	GX.slow_memory = GX.rate < 250;
}
/* before a picture is taken. (The buffers stay until the context ends: the frontend may look at the last one again.) */
static void gl_other_way(void)
{
	if (!GX.slow_memory || !GX.compute)
		return;
	memset(GX.p, 0, sizeof GX.p);
	GX.cur = 0;
	GX.mid = 0;
	GX.mid_size = 0;
	GX.program = gl_program();
	if (!GX.program)
		V.lost = true;
#if defined(PTVK_SYS_PSX)
	pt_gl_picture = NULL;
#endif
	say("that is too slow: pictures are read without a compute shader");
}
static void gl_give(struct pic *s)
{
	unsigned i;
	double t;
	s->frame = false;
	gl_wait(s);
	t = M.on ? now_ms() : 0;
	if (!V.lost && !GX.compute) {	/* it is there: nothing to wait for */
		gl.glBindFramebuffer(GL_FRAMEBUFFER, s->fbo);
		gl.glBindBuffer(GL_PIXEL_PACK_BUFFER, 0);
		gl.glPixelStorei(GL_PACK_ALIGNMENT, 4);
		gl.glPixelStorei(GL_PACK_ROW_LENGTH, 0);
		gl.glPixelStorei(GL_PACK_SKIP_ROWS, 0);
		gl.glPixelStorei(GL_PACK_SKIP_PIXELS, 0);
		gl.glReadPixels(0, 0, (GLsizei)s->pw, (GLsizei)s->ph, GL_RGBA, GL_UNSIGNED_BYTE, s->mem);
		gl.glBindFramebuffer(GL_FRAMEBUFFER, GX.fbo);
	} else if (!V.lost) {
		gl.glBindBuffer(GL_PIXEL_PACK_BUFFER, s->buf);
		s->map = gl.glMapBufferRange(GL_PIXEL_PACK_BUFFER, 0, (GLsizeiptr)s->pw * (s->ph + 1) * 4, GL_MAP_READ_BIT);
		gl.glBindBuffer(GL_PIXEL_PACK_BUFFER, 0);
	}
	if (M.on)
		M.copy += now_ms() - t;
	gl_memory_check(s);
	show(GX.compute ? s->map : V.lost ? NULL : s->mem, s->pw, s->ph, (size_t)s->pw * 4);
	if (s->map)		/* the one before: until now the frontend could look at it again */
		for (i = 0; i < GL_PICS; i++)
			if (&GX.p[i] != s)
				gl_unmap(&GX.p[i]);
}
static bool gl_soon(struct pic *s)
{
	double from = now_ms(), until = soon_until();
	bool there;
	if (!until)
		return false;
	gl.glFlush();
	while (!(there = gl_ready(s)) && now_ms() < until) {
		double left = until - now_ms();
		if (left > 0)
			gl.glClientWaitSync(s->fence, 0, (GLuint64)(left * 1e6));
		if (now_ms() < until)
			usleep(100);
	}
	soon_was(there, from);
	return there;
}
/* (the same order as Vulkan's: see refresh) */
static void gl_refresh(const void *data, unsigned w, unsigned h)
{
	struct pic *s, *old = NULL;
	bool frame = false;
	unsigned i;
	gl_other_way();
	s = &GX.p[GX.cur];
	for (i = 0; i < GL_PICS; i++)
		if (GX.p[i].frame)
			old = &GX.p[i];
	if (data && w && h && !V.lost && (GX.from.tex || (w <= GX.w && h <= GX.h)) && (frame = gl_take(s, w, h))) {
		s->frame = true;
		GX.cur = (GX.cur + 1) % GL_PICS;
		if (V.gpu_ms > 0) {
			double t = now_ms();
			s->done_at = V.gpu_free = (t > V.gpu_free ? t : V.gpu_free) + V.gpu_ms;
		}
	}
	if (frame && !V.lost && gl_soon(s)) {
		if (old)
			old->frame = false;
		gl_give(s);
	} else if (old && (frame || V.lost || gl_ready(old)))
		gl_give(old);
	else
		show(NULL, w, h, 0);
}

#if defined(PTVK_SYS_PSX)
static void refresh(const void *data, unsigned w, unsigned h, size_t pitch);
static bool gl_picture(unsigned texture, const int32_t view[4], const int32_t active[4], unsigned w, unsigned h)
{
	gl_other_way();
	if (!GX.compute)
		return false;
	GX.from.tex = texture;
	memcpy(GX.from.view, view, sizeof GX.from.view);
	memcpy(GX.from.active, active, sizeof GX.from.active);
	refresh(RETRO_HW_FRAME_BUFFER_VALID, w, h, 0);
	GX.from.tex = 0;
	return true;
}
#endif
static void trace_gl(void);
static bool tracing(void);
static bool gl_begin(void)	/* with the context current: what we draw with, then the emulator's own */
{
	if (tracing())
		trace_gl();
	gl.glGenVertexArrays(1, &GX.vao);
	GX.program = gl_program();
	if (!GX.program || !gl_target()) {
		say("our own context cannot draw");
		return false;
	}
	gl.glClearColor(0, 0, 0, 1);
	gl.glClear(GL_COLOR_BUFFER_BIT);
#if defined(PTVK_SYS_PSX)
	pt_gl_picture = GX.compute ? gl_picture : NULL;
#endif
	V.ready = true;
	if (hw.context_reset)
		hw.context_reset();
	return true;
}
/* A frontend that starts its screen anew may end the display, and our context with it: another one, and the emulator
 * starts drawing afresh, as it does in a frontend's own context */
static void gl_again(void)
{
	EGLint why = gl.eglGetError();
	if (why == EGL_BAD_ACCESS) {	/* not lost: the thread that goes ahead is drawing with it */
		park();
		if (gl_current(true))
			return;
		why = gl.eglGetError();
	}
	say("the context was lost (%#x): another one", (unsigned)why);
	memset(GX.p, 0, sizeof GX.p);
	GX.fbo = GX.tex = GX.depth = GX.program = GX.vao = GX.mid = 0;
	GX.mid_size = 0;
	GX.w = GX.h = GX.cur = 0;
	GX.ctx = EGL_NO_CONTEXT;
	GX.surface = EGL_NO_SURFACE;
	V.ready = false;
	if (!gl_open() || !gl_current(true)) {
		V.lost = true;
		GX.ctx = EGL_NO_CONTEXT;
		return;
	}
	if (hw.context_destroy)		/* (what it deletes is not there: nothing happens) */
		hw.context_destroy();
	if (!gl_begin())
		V.lost = true;
}
static void gl_enter(void)
{
	if (GX.ctx == EGL_NO_CONTEXT || GX.in++)
		return;
	if (on_thread() && gl.eglGetCurrentContext() == GX.ctx)	/* kept (gl_release) */
		return;
	gl_note();
	if (GX.lose && !--GX.lose) {	/* tests: what the end of its display leaves */
		gl.eglDestroyContext(GX.dpy, GX.ctx);
		GX.ctx = (EGLContext)1;
	}
	if (!gl_current(true))
		gl_again();
}
static void gl_leave(void)
{
	if (!GX.in || --GX.in || on_thread())
		return;
	gl_back();
}
/* around what the frontend is called for */
static void gl_out(void)
{
	if (GX.in && !on_thread())
		gl_back();
}
static void gl_in(void)
{
	if (GX.in && !on_thread() && GX.ctx != EGL_NO_CONTEXT) {
		gl_note();
		if (!gl_current(true))
			gl_again();
	}
}
/* the thread that goes ahead keeps the context from frame to frame, and lets go when somebody else may need it */
static void gl_release(void)
{
	if (GX.ctx != EGL_NO_CONTEXT)
		gl_current(false);
}
static bool gl_start(void)
{
	struct retro_system_av_info av;
	bool ok;
	memset(&av, 0, sizeof av);
	((void (*)(struct retro_system_av_info *))sym("retro_get_system_av_info"))(&av);
	gl_sizes(&av.geometry);
	V.gpu_ms = getenv("PTVK_TEST_GPU") ? atof(getenv("PTVK_TEST_GPU")) : 0;
	GX.lose = getenv("PTVK_TEST_LOSE") ? (unsigned)atoi(getenv("PTVK_TEST_LOSE")) : 0;
	gl_enter();
	ok = GX.ctx != EGL_NO_CONTEXT && !V.lost && gl_begin();
	gl_leave();
	return ok;
}
/* @unload: the emulator's own end, which still deletes things of its own */
static void gl_stop(void (*unload)(void))
{
	unsigned i;
	gl_enter();
	if (V.ready && hw.context_destroy)
		hw.context_destroy();
	if (unload)
		unload();
	if (GX.ctx != EGL_NO_CONTEXT) {
		for (i = 0; i < GL_PICS && V.ready; i++)
			gl_free(&GX.p[i]);
		gl_leave();
		gl.eglDestroyContext(GX.dpy, GX.ctx);	/* and all that is left in it */
		if (GX.surface != EGL_NO_SURFACE)
			gl.eglDestroySurface(GX.dpy, GX.surface);
	}
	GX.ctx = EGL_NO_CONTEXT;
	GX.surface = EGL_NO_SURFACE;
	memset(GX.p, 0, sizeof GX.p);
	GX.fbo = GX.tex = GX.depth = GX.program = GX.vao = GX.mid = 0;
	GX.mid_size = 0;
	GX.checked = 0;
	GX.rate = 0;
	GX.slow_memory = false;
	GX.w = GX.h = GX.want_w = GX.want_h = GX.cur = GX.in = 0;
#if defined(PTVK_SYS_PSX)
	pt_gl_picture = NULL;
#endif
	memset(&V, 0, sizeof V);
}
