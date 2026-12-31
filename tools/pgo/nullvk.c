/* A Vulkan driver that takes every order and draws nothing: for counting and profiling what the processor does. Tests only. */
#define VK_NO_PROTOTYPES
#include <vulkan/vulkan.h>
#include <stdlib.h>
#include <string.h>
#include <stdio.h>
struct o { VkDeviceSize size; void *mem; };
#define FN(r, n, ...) static VKAPI_ATTR r VKAPI_CALL n(__VA_ARGS__)
#define A const VkAllocationCallbacks *a
static struct o *mk(VkDeviceSize s) { struct o *x = calloc(1, sizeof *x); x->size = s; return x; }
FN(VkResult, ok, void) { return VK_SUCCESS; }
FN(VkResult, create, VkDevice d, const void *i, A, uint64_t *out) { *out = (uint64_t)(uintptr_t)mk(64); return VK_SUCCESS; }
FN(void, destroy, VkDevice d, uint64_t h, A) { free((void *)(uintptr_t)h); }
FN(VkResult, img, VkDevice d, const VkImageCreateInfo *i, A, uint64_t *out)
{ *out = (uintptr_t)mk(((VkDeviceSize)i->extent.width * i->extent.height * 8 * i->arrayLayers + 4095) & ~4095ull); return VK_SUCCESS; }
FN(VkResult, buf, VkDevice d, const VkBufferCreateInfo *i, A, uint64_t *out) { *out = (uintptr_t)mk((i->size + 255) & ~255ull); return VK_SUCCESS; }
FN(void, req, VkDevice d, uint64_t h, VkMemoryRequirements *r) { r->size = ((struct o *)(uintptr_t)h)->size; r->alignment = 256; r->memoryTypeBits = 1; }
FN(VkResult, bindb, VkDevice d, uint64_t b, uint64_t m, VkDeviceSize off) { ((struct o *)(uintptr_t)b)->mem = (void *)(uintptr_t)m; return VK_SUCCESS; }
FN(void, i2b, VkCommandBuffer c, uint64_t im, VkImageLayout l, uint64_t b, uint32_t n, const VkBufferImageCopy *r)
{
	struct o *m = ((struct o *)(uintptr_t)b)->mem; unsigned char *p = m ? m->mem : NULL;
	if (!p || r->imageExtent.width != 64 || r->imageExtent.height != 64 || m->size < 64 * 64 * 4 || !getenv("NULLVK_PROBE")) return;
	for (int i = 0; i < 64 * 64; i++, p += 4) { int left = i % 64 < 32; p[0] = left ? 255 : 0; p[1] = left ? 128 : 0; p[2] = left ? 0 : 255; p[3] = 255; }
}
FN(VkResult, alloc, VkDevice d, const VkMemoryAllocateInfo *i, A, uint64_t *out)
{ struct o *x = mk(i->allocationSize); *out = (uintptr_t)x; return VK_SUCCESS; }
FN(void, freem, VkDevice d, uint64_t h, A) { struct o *x = (void *)(uintptr_t)h; if (x) { free(x->mem); free(x); } }
FN(VkResult, map, VkDevice d, uint64_t h, VkDeviceSize off, VkDeviceSize s, VkFlags f, void **p)
{ struct o *x = (void *)(uintptr_t)h; if (!x->mem) x->mem = calloc(1, x->size); *p = (char *)x->mem + off; return VK_SUCCESS; }
FN(VkResult, pipes, VkDevice d, VkPipelineCache c, uint32_t n, const void *i, A, uint64_t *out) { while (n--) *out++ = (uintptr_t)mk(64); return VK_SUCCESS; }
FN(VkResult, cachedata, VkDevice d, VkPipelineCache c, size_t *n, void *p) { *n = 0; return VK_SUCCESS; }
FN(VkResult, sets, VkDevice d, const VkDescriptorSetAllocateInfo *i, uint64_t *out)
{ static uint64_t k = 0x1000; for (uint32_t j = 0; j < i->descriptorSetCount; j++) out[j] = __atomic_add_fetch(&k, 16, 5); return VK_SUCCESS; }
FN(VkResult, cmds, VkDevice d, const VkCommandBufferAllocateInfo *i, void **out) { for (uint32_t j = 0; j < i->commandBufferCount; j++) out[j] = mk(64); return VK_SUCCESS; }
FN(VkResult, inst, const void *i, A, void **out) { *out = mk(64); return VK_SUCCESS; }
FN(VkResult, dev, VkPhysicalDevice g, const void *i, A, void **out) { *out = mk(64); return VK_SUCCESS; }
FN(VkResult, gpus, VkInstance i, uint32_t *n, void **out) { static struct o g; if (out && *n) *out = &g; *n = 1; return VK_SUCCESS; }
FN(void, queue, VkDevice d, uint32_t f, uint32_t i, void **out) { static struct o q; *out = &q; }
FN(void, feats, VkPhysicalDevice g, VkPhysicalDeviceFeatures *f)
{ memset(f, 0, sizeof *f); f->depthClamp = f->shaderClipDistance = f->samplerAnisotropy = f->fragmentStoresAndAtomics = f->independentBlend = f->dualSrcBlend = 1; }
FN(void, feats2, VkPhysicalDevice g, VkPhysicalDeviceFeatures2 *f) { feats(g, &f->features); }
FN(void, props, VkPhysicalDevice g, VkPhysicalDeviceProperties *p)
{
	memset(p, 0, sizeof *p); p->apiVersion = VK_API_VERSION_1_1; p->vendorID = 0x13b5; p->deviceID = 0x74021000; p->deviceType = VK_PHYSICAL_DEVICE_TYPE_INTEGRATED_GPU;
	strcpy(p->deviceName, "nullvk");
	VkPhysicalDeviceLimits *l = &p->limits;
	l->maxImageDimension2D = 8192; l->maxPushConstantsSize = 128; l->maxBoundDescriptorSets = 4; l->maxUniformBufferRange = 65536; l->maxSamplerAnisotropy = 16;
	l->minUniformBufferOffsetAlignment = l->minStorageBufferOffsetAlignment = l->nonCoherentAtomSize = 64; l->optimalBufferCopyOffsetAlignment = l->optimalBufferCopyRowPitchAlignment = 4;
	l->framebufferColorSampleCounts = l->framebufferDepthSampleCounts = 1; l->maxColorAttachments = 4; l->maxVertexInputBindings = l->maxVertexInputAttributes = 16;
	l->lineWidthRange[0] = l->lineWidthRange[1] = 1; l->maxClipDistances = 8; l->maxFramebufferWidth = l->maxFramebufferHeight = 8192; l->maxSamplerLodBias = 15;
	l->maxStorageBufferRange = 1 << 27; l->maxTexelBufferElements = 65536; l->maxPerStageDescriptorSamplers = 128; l->maxMemoryAllocationCount = 4096; l->maxViewports = 1;
}
FN(void, memp, VkPhysicalDevice g, VkPhysicalDeviceMemoryProperties *m)
{ memset(m, 0, sizeof *m); m->memoryTypeCount = m->memoryHeapCount = 1; m->memoryTypes[0].propertyFlags = 15; m->memoryHeaps[0].size = 512u << 20; m->memoryHeaps[0].flags = 1; }
FN(void, fams, VkPhysicalDevice g, uint32_t *n, VkQueueFamilyProperties *q)
{ if (q && *n) { memset(q, 0, sizeof *q); q->queueFlags = 7; q->queueCount = 1; q->timestampValidBits = 0; q->minImageTransferGranularity = (VkExtent3D){1, 1, 1}; } *n = 1; }
FN(void, fmt, VkPhysicalDevice g, VkFormat f, VkFormatProperties *p) { p->linearTilingFeatures = p->optimalTilingFeatures = p->bufferFeatures = 0x1ffff; }
FN(VkResult, exts, VkPhysicalDevice g, const char *l, uint32_t *n, VkExtensionProperties *e) { *n = 0; return VK_SUCCESS; }
FN(VkResult, iexts, const char *l, uint32_t *n, void *e) { *n = 0; return VK_SUCCESS; }
FN(VkResult, iver, uint32_t *v) { *v = VK_API_VERSION_1_1; return VK_SUCCESS; }
__attribute__((visibility("default"))) PFN_vkVoidFunction vkGetInstanceProcAddr(void *i, const char *n);
#define IS(s, f) if (!strcmp(n, "vk" s)) return (PFN_vkVoidFunction)f;
PFN_vkVoidFunction vkGetInstanceProcAddr(void *i, const char *n)
{
	IS("GetInstanceProcAddr", vkGetInstanceProcAddr) IS("GetDeviceProcAddr", vkGetInstanceProcAddr)
	IS("CreateInstance", inst) IS("CreateDevice", dev) IS("EnumeratePhysicalDevices", gpus) IS("GetDeviceQueue", queue)
	IS("GetPhysicalDeviceFeatures", feats) IS("GetPhysicalDeviceFeatures2", feats2) IS("GetPhysicalDeviceProperties", props)
	IS("GetPhysicalDeviceMemoryProperties", memp) IS("GetPhysicalDeviceQueueFamilyProperties", fams) IS("GetPhysicalDeviceFormatProperties", fmt)
	IS("EnumerateDeviceExtensionProperties", exts) IS("EnumerateInstanceExtensionProperties", iexts) IS("EnumerateInstanceVersion", iver)
	IS("EnumerateInstanceLayerProperties", NULL) IS("CreateImage", img) IS("CreateBuffer", buf) IS("GetImageMemoryRequirements", req) IS("GetBufferMemoryRequirements", req)
	IS("AllocateMemory", alloc) IS("FreeMemory", freem) IS("BindBufferMemory", bindb) IS("CmdCopyImageToBuffer", i2b) IS("MapMemory", map) IS("CreateGraphicsPipelines", pipes) IS("CreateComputePipelines", pipes)
	IS("GetPipelineCacheData", cachedata) IS("AllocateDescriptorSets", sets) IS("AllocateCommandBuffers", cmds)
	IS("DestroyInstance", ok) IS("DestroyDevice", ok)
	if (strstr(n, "2KHR") || strstr(n, "EXT") || strstr(n, "KHR")) return NULL;
	if (!strncmp(n, "vkCreate", 8)) return (PFN_vkVoidFunction)create;
	if (!strncmp(n, "vkDestroy", 9)) return (PFN_vkVoidFunction)destroy;
	return (PFN_vkVoidFunction)ok;
}
