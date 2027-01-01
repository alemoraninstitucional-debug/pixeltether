/* ptvk_probe, from SP Kit's vkprobe: dibuja un triangulo con textura en 64x64, lo lee y lo comprueba.
 * 0 = el driver sirve; 2 = no carga; 3 = una llamada fallo; 4 = la imagen no es la esperada. MIT. */
#define _GNU_SOURCE
#include <dlfcn.h>
#include <link.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <stdint.h>
#include <unistd.h>
#include <time.h>
#define VK_NO_PROTOTYPES
#include <vulkan/vulkan.h>
#include "ptvk_driver.h"
#include "vs.h"
#include "fs.h"
static PFN_vkGetInstanceProcAddr gip; static PFN_vkGetDeviceProcAddr gdp; static VkInstance I; static VkDevice D; static VkPhysicalDeviceMemoryProperties mp;
#define DF(n) PFN_vk##n n=(PFN_vk##n)gdp(D,"vk" #n); if(!n){snprintf(out,outn,"no vk" #n);return 3;}
#define IF(n) PFN_vk##n n=(PFN_vk##n)gip(I,"vk" #n); if(!n){snprintf(out,outn,"no vk" #n);return 3;}
#define OK(x) do{VkResult r_=(x);if(r_){snprintf(out,outn,"%d in %.80s",r_,#x);return 3;}}while(0)
static int mt(uint32_t bits,uint32_t want){for(uint32_t i=0;i<mp.memoryTypeCount;i++)if((bits>>i&1)&&(mp.memoryTypes[i].propertyFlags&want)==want)return i;return -1;}
static int measuring;
/* Which build of the driver this is, by what the file says of itself (its GNU build id): a newer one may have the same name and
 * the same GPU. 0: it does not say. (ptvk) */
static int no_clip;
static uint32_t build;
static int build_of(struct dl_phdr_info *o,size_t n,void *at){int i,in=0; (void)n;
 for(i=0;i<o->dlpi_phnum;i++){const ElfW(Phdr)*h=&o->dlpi_phdr[i]; if(h->p_type==PT_LOAD&&(uintptr_t)at-o->dlpi_addr-h->p_vaddr<h->p_memsz)in=1;}
 for(i=0;in&&i<o->dlpi_phnum;i++){const ElfW(Phdr)*h=&o->dlpi_phdr[i]; const char*p=(const char*)o->dlpi_addr+h->p_vaddr,*e=p+h->p_memsz; if(h->p_type!=PT_NOTE)continue;
  while(p+12<=e){const uint32_t*w=(const uint32_t*)p; const unsigned char*d=(const unsigned char*)p+12+((w[0]+3)&~3u); if((const char*)d+w[1]>e)break;
   if(w[2]==3&&w[0]==4&&!memcmp(p+12,"GNU",4)){uint32_t k,x=2166136261u; for(k=0;k<w[1];k++)x=(x^d[k])*16777619u; build=x; return 1;}
   p=(const char*)d+((w[1]+3)&~3u);}}
 return in;}
static double ms_now(void){struct timespec t; clock_gettime(CLOCK_MONOTONIC,&t); return t.tv_sec*1e3+t.tv_nsec/1e6;}
int ptvk_probe(void *gipa, char *out, size_t outn){
 gip=(PFN_vkGetInstanceProcAddr)gipa;
 PFN_vkCreateInstance ci=(PFN_vkCreateInstance)gip(0,"vkCreateInstance"); if(!ci)return 2;
 VkApplicationInfo ai={VK_STRUCTURE_TYPE_APPLICATION_INFO,0,"vkprobe",1,0,0,VK_API_VERSION_1_1};
 VkInstanceCreateInfo ic={VK_STRUCTURE_TYPE_INSTANCE_CREATE_INFO,0,0,&ai}; OK(ci(&ic,0,&I));
 IF(EnumeratePhysicalDevices) IF(GetPhysicalDeviceProperties) IF(GetPhysicalDeviceMemoryProperties) IF(CreateDevice) gdp=(PFN_vkGetDeviceProcAddr)gip(I,"vkGetDeviceProcAddr");
 uint32_t n=1; VkPhysicalDevice P; VkResult er=EnumeratePhysicalDevices(I,&n,&P); if(er<0||!n){snprintf(out,outn,"no GPU (%d)",er);return 3;}
 VkPhysicalDeviceProperties pp; GetPhysicalDeviceProperties(P,&pp); GetPhysicalDeviceMemoryProperties(P,&mp);
 snprintf(out,outn,"%s, Vulkan %u.%u, %llu MiB",pp.deviceName,VK_VERSION_MAJOR(pp.apiVersion),VK_VERSION_MINOR(pp.apiVersion),(unsigned long long)mp.memoryHeaps[0].size>>20);
 {IF(GetPhysicalDeviceFeatures) VkPhysicalDeviceFeatures f; GetPhysicalDeviceFeatures(P,&f); no_clip=!f.depthClamp||!f.shaderClipDistance;}
 if(pp.deviceType==VK_PHYSICAL_DEVICE_TYPE_CPU&&!getenv("PTVK_ALLOW_CPU"))return 5;
 float one=1; VkDeviceQueueCreateInfo qi={VK_STRUCTURE_TYPE_DEVICE_QUEUE_CREATE_INFO,0,0,0,1,&one}; VkDeviceCreateInfo dc={VK_STRUCTURE_TYPE_DEVICE_CREATE_INFO,0,0,1,&qi}; OK(CreateDevice(P,&dc,0,&D)); dl_iterate_phdr(build_of,(void*)gdp(D,"vkCmdDraw")); if(!build)build=pp.driverVersion;
 DF(GetDeviceQueue) DF(CreateImage) DF(GetImageMemoryRequirements) DF(AllocateMemory) DF(BindImageMemory) DF(CreateImageView) DF(CreateBuffer) DF(GetBufferMemoryRequirements) DF(BindBufferMemory) DF(MapMemory)
 DF(CreateRenderPass) DF(CreateFramebuffer) DF(CreateShaderModule) DF(CreateDescriptorSetLayout) DF(CreatePipelineLayout) DF(CreateGraphicsPipelines) DF(CreateDescriptorPool) DF(AllocateDescriptorSets) DF(UpdateDescriptorSets) DF(CreateSampler)
 DF(CreateCommandPool) DF(AllocateCommandBuffers) DF(BeginCommandBuffer) DF(EndCommandBuffer) DF(CmdPipelineBarrier) DF(CmdCopyBufferToImage) DF(CmdCopyImageToBuffer) DF(CmdBeginRenderPass) DF(CmdEndRenderPass) DF(CmdBindPipeline) DF(CmdBindVertexBuffers) DF(CmdBindDescriptorSets) DF(CmdDraw) DF(QueueSubmit) DF(CreateFence) DF(WaitForFences) DF(ResetFences) DF(DeviceWaitIdle) DF(DestroyDevice)
 VkQueue Q; GetDeviceQueue(D,0,0,&Q);
 /* 0 destino 64x64, 1 textura 2x2 */
 VkImage im[2]; VkImageView iv[2]; for(int i=0;i<2;i++){uint32_t s=i?2:64; VkImageCreateInfo x={VK_STRUCTURE_TYPE_IMAGE_CREATE_INFO,0,0,VK_IMAGE_TYPE_2D,VK_FORMAT_R8G8B8A8_UNORM,{s,s,1},1,1,1,VK_IMAGE_TILING_OPTIMAL,i?VK_IMAGE_USAGE_SAMPLED_BIT|VK_IMAGE_USAGE_TRANSFER_DST_BIT:VK_IMAGE_USAGE_COLOR_ATTACHMENT_BIT|VK_IMAGE_USAGE_TRANSFER_SRC_BIT}; OK(CreateImage(D,&x,0,&im[i]));
  VkMemoryRequirements r; GetImageMemoryRequirements(D,im[i],&r); VkMemoryAllocateInfo a={VK_STRUCTURE_TYPE_MEMORY_ALLOCATE_INFO,0,r.size,mt(r.memoryTypeBits,VK_MEMORY_PROPERTY_DEVICE_LOCAL_BIT)}; VkDeviceMemory m; OK(AllocateMemory(D,&a,0,&m)); OK(BindImageMemory(D,im[i],m,0));
  VkImageViewCreateInfo y={VK_STRUCTURE_TYPE_IMAGE_VIEW_CREATE_INFO,0,0,im[i],VK_IMAGE_VIEW_TYPE_2D,VK_FORMAT_R8G8B8A8_UNORM,{0,0,0,0},{1,0,1,0,1}}; OK(CreateImageView(D,&y,0,&iv[i]));}
 /* 0 vertices, 1 uniform, 2 textura, 3 lectura */
 VkBuffer b[4]; uint8_t*mapa[4]; uint32_t bs[4]={24,16,16,64*64*4}; VkBufferUsageFlags bu[4]={VK_BUFFER_USAGE_VERTEX_BUFFER_BIT,VK_BUFFER_USAGE_UNIFORM_BUFFER_BIT,VK_BUFFER_USAGE_TRANSFER_SRC_BIT,VK_BUFFER_USAGE_TRANSFER_DST_BIT};
 for(int i=0;i<4;i++){VkBufferCreateInfo x={VK_STRUCTURE_TYPE_BUFFER_CREATE_INFO,0,0,bs[i],bu[i]}; OK(CreateBuffer(D,&x,0,&b[i])); VkMemoryRequirements r; GetBufferMemoryRequirements(D,b[i],&r); int t=mt(r.memoryTypeBits,VK_MEMORY_PROPERTY_HOST_VISIBLE_BIT|VK_MEMORY_PROPERTY_HOST_COHERENT_BIT); if(t<0){snprintf(out,outn,"no coherent memory");return 3;}
  VkMemoryAllocateInfo a={VK_STRUCTURE_TYPE_MEMORY_ALLOCATE_INFO,0,r.size,t}; VkDeviceMemory m; OK(AllocateMemory(D,&a,0,&m)); OK(BindBufferMemory(D,b[i],m,0)); OK(MapMemory(D,m,0,VK_WHOLE_SIZE,0,(void**)&mapa[i]));}
 float vx[6]={-1,-1,3,-1,-1,3}; memcpy(mapa[0],vx,24); float col[4]={1,.5f,0,1}; memcpy(mapa[1],col,16); memset(mapa[2],255,16); memset(mapa[3],0x55,bs[3]);
 VkAttachmentDescription ad={0,VK_FORMAT_R8G8B8A8_UNORM,1,VK_ATTACHMENT_LOAD_OP_CLEAR,VK_ATTACHMENT_STORE_OP_STORE,VK_ATTACHMENT_LOAD_OP_DONT_CARE,VK_ATTACHMENT_STORE_OP_DONT_CARE,VK_IMAGE_LAYOUT_UNDEFINED,VK_IMAGE_LAYOUT_TRANSFER_SRC_OPTIMAL}; VkAttachmentReference ar={0,VK_IMAGE_LAYOUT_COLOR_ATTACHMENT_OPTIMAL}; VkSubpassDescription sd={0,0,0,0,1,&ar};
 VkSubpassDependency dep={0,VK_SUBPASS_EXTERNAL,VK_PIPELINE_STAGE_COLOR_ATTACHMENT_OUTPUT_BIT,VK_PIPELINE_STAGE_TRANSFER_BIT,VK_ACCESS_COLOR_ATTACHMENT_WRITE_BIT,VK_ACCESS_TRANSFER_READ_BIT}; VkRenderPassCreateInfo rc={VK_STRUCTURE_TYPE_RENDER_PASS_CREATE_INFO,0,0,1,&ad,1,&sd,1,&dep}; VkRenderPass rp; OK(CreateRenderPass(D,&rc,0,&rp));
 VkFramebufferCreateInfo fc={VK_STRUCTURE_TYPE_FRAMEBUFFER_CREATE_INFO,0,0,rp,1,&iv[0],64,64,1}; VkFramebuffer fb; OK(CreateFramebuffer(D,&fc,0,&fb));
 VkShaderModuleCreateInfo s1={VK_STRUCTURE_TYPE_SHADER_MODULE_CREATE_INFO,0,0,sizeof vs_spv,vs_spv},s2={VK_STRUCTURE_TYPE_SHADER_MODULE_CREATE_INFO,0,0,sizeof fs_spv,fs_spv}; VkShaderModule m1,m2; OK(CreateShaderModule(D,&s1,0,&m1)); OK(CreateShaderModule(D,&s2,0,&m2));
 VkDescriptorSetLayoutBinding lb[2]={{0,VK_DESCRIPTOR_TYPE_UNIFORM_BUFFER,1,VK_SHADER_STAGE_FRAGMENT_BIT},{1,VK_DESCRIPTOR_TYPE_COMBINED_IMAGE_SAMPLER,1,VK_SHADER_STAGE_FRAGMENT_BIT}}; VkDescriptorSetLayoutCreateInfo lc={VK_STRUCTURE_TYPE_DESCRIPTOR_SET_LAYOUT_CREATE_INFO,0,0,2,lb}; VkDescriptorSetLayout dl; OK(CreateDescriptorSetLayout(D,&lc,0,&dl));
 VkPipelineLayoutCreateInfo pc={VK_STRUCTURE_TYPE_PIPELINE_LAYOUT_CREATE_INFO,0,0,1,&dl}; VkPipelineLayout pl; OK(CreatePipelineLayout(D,&pc,0,&pl));
 VkPipelineShaderStageCreateInfo ss[2]={{VK_STRUCTURE_TYPE_PIPELINE_SHADER_STAGE_CREATE_INFO,0,0,VK_SHADER_STAGE_VERTEX_BIT,m1,"main"},{VK_STRUCTURE_TYPE_PIPELINE_SHADER_STAGE_CREATE_INFO,0,0,VK_SHADER_STAGE_FRAGMENT_BIT,m2,"main"}};
 VkVertexInputBindingDescription vb={0,8,0}; VkVertexInputAttributeDescription va={0,0,VK_FORMAT_R32G32_SFLOAT,0}; VkPipelineVertexInputStateCreateInfo vi={VK_STRUCTURE_TYPE_PIPELINE_VERTEX_INPUT_STATE_CREATE_INFO,0,0,1,&vb,1,&va}; VkPipelineInputAssemblyStateCreateInfo ia={VK_STRUCTURE_TYPE_PIPELINE_INPUT_ASSEMBLY_STATE_CREATE_INFO,0,0,VK_PRIMITIVE_TOPOLOGY_TRIANGLE_LIST};
 VkViewport vp={0,0,64,64,0,1}; VkRect2D sc={{0,0},{32,64}}; VkPipelineViewportStateCreateInfo vs={VK_STRUCTURE_TYPE_PIPELINE_VIEWPORT_STATE_CREATE_INFO,0,0,1,&vp,1,&sc}; VkPipelineRasterizationStateCreateInfo rs={VK_STRUCTURE_TYPE_PIPELINE_RASTERIZATION_STATE_CREATE_INFO}; rs.lineWidth=1;
 VkPipelineMultisampleStateCreateInfo ms={VK_STRUCTURE_TYPE_PIPELINE_MULTISAMPLE_STATE_CREATE_INFO,0,0,VK_SAMPLE_COUNT_1_BIT}; VkPipelineColorBlendAttachmentState ba={0}; ba.colorWriteMask=15; VkPipelineColorBlendStateCreateInfo cb={VK_STRUCTURE_TYPE_PIPELINE_COLOR_BLEND_STATE_CREATE_INFO,0,0,0,0,1,&ba};
 VkGraphicsPipelineCreateInfo gp={VK_STRUCTURE_TYPE_GRAPHICS_PIPELINE_CREATE_INFO,0,0,2,ss,&vi,&ia,0,&vs,&rs,&ms,0,&cb,0,pl,rp,0}; VkPipeline pi; OK(CreateGraphicsPipelines(D,0,1,&gp,0,&pi));
 VkSamplerCreateInfo sa={VK_STRUCTURE_TYPE_SAMPLER_CREATE_INFO}; VkSampler sm; OK(CreateSampler(D,&sa,0,&sm)); VkDescriptorPoolSize ps[2]={{VK_DESCRIPTOR_TYPE_UNIFORM_BUFFER,1},{VK_DESCRIPTOR_TYPE_COMBINED_IMAGE_SAMPLER,1}}; VkDescriptorPoolCreateInfo dp={VK_STRUCTURE_TYPE_DESCRIPTOR_POOL_CREATE_INFO,0,0,1,2,ps}; VkDescriptorPool pool; OK(CreateDescriptorPool(D,&dp,0,&pool));
 VkDescriptorSetAllocateInfo da={VK_STRUCTURE_TYPE_DESCRIPTOR_SET_ALLOCATE_INFO,0,pool,1,&dl}; VkDescriptorSet ds; OK(AllocateDescriptorSets(D,&da,&ds)); VkDescriptorBufferInfo bi={b[1],0,16}; VkDescriptorImageInfo ii={sm,iv[1],VK_IMAGE_LAYOUT_SHADER_READ_ONLY_OPTIMAL};
 VkWriteDescriptorSet w[2]={{VK_STRUCTURE_TYPE_WRITE_DESCRIPTOR_SET,0,ds,0,0,1,VK_DESCRIPTOR_TYPE_UNIFORM_BUFFER,0,&bi},{VK_STRUCTURE_TYPE_WRITE_DESCRIPTOR_SET,0,ds,1,0,1,VK_DESCRIPTOR_TYPE_COMBINED_IMAGE_SAMPLER,&ii}}; UpdateDescriptorSets(D,2,w,0,0);
 VkCommandPoolCreateInfo cp={VK_STRUCTURE_TYPE_COMMAND_POOL_CREATE_INFO}; VkCommandPool cpool; OK(CreateCommandPool(D,&cp,0,&cpool)); VkCommandBufferAllocateInfo ca={VK_STRUCTURE_TYPE_COMMAND_BUFFER_ALLOCATE_INFO,0,cpool,VK_COMMAND_BUFFER_LEVEL_PRIMARY,1}; VkCommandBuffer C; OK(AllocateCommandBuffers(D,&ca,&C));
 VkCommandBufferBeginInfo bg={VK_STRUCTURE_TYPE_COMMAND_BUFFER_BEGIN_INFO}; OK(BeginCommandBuffer(C,&bg));
 VkImageMemoryBarrier mb={VK_STRUCTURE_TYPE_IMAGE_MEMORY_BARRIER,0,0,VK_ACCESS_TRANSFER_WRITE_BIT,VK_IMAGE_LAYOUT_UNDEFINED,VK_IMAGE_LAYOUT_TRANSFER_DST_OPTIMAL,VK_QUEUE_FAMILY_IGNORED,VK_QUEUE_FAMILY_IGNORED,im[1],{1,0,1,0,1}}; CmdPipelineBarrier(C,VK_PIPELINE_STAGE_HOST_BIT,VK_PIPELINE_STAGE_TRANSFER_BIT,0,0,0,0,0,1,&mb);
 VkBufferImageCopy bc={0,0,0,{1,0,0,1},{0,0,0},{2,2,1}}; CmdCopyBufferToImage(C,b[2],im[1],VK_IMAGE_LAYOUT_TRANSFER_DST_OPTIMAL,1,&bc); mb.srcAccessMask=VK_ACCESS_TRANSFER_WRITE_BIT; mb.dstAccessMask=VK_ACCESS_SHADER_READ_BIT; mb.oldLayout=mb.newLayout; mb.newLayout=VK_IMAGE_LAYOUT_SHADER_READ_ONLY_OPTIMAL; CmdPipelineBarrier(C,VK_PIPELINE_STAGE_TRANSFER_BIT,VK_PIPELINE_STAGE_FRAGMENT_SHADER_BIT,0,0,0,0,0,1,&mb);
 VkClearValue cl={{{0,0,1,1}}}; VkRenderPassBeginInfo rb={VK_STRUCTURE_TYPE_RENDER_PASS_BEGIN_INFO,0,rp,fb,{{0,0},{64,64}},1,&cl}; CmdBeginRenderPass(C,&rb,0); CmdBindPipeline(C,0,pi); VkDeviceSize z=0; CmdBindVertexBuffers(C,0,1,&b[0],&z); CmdBindDescriptorSets(C,0,pl,0,1,&ds,0,0); CmdDraw(C,3,1,0,0); CmdEndRenderPass(C);
 VkBufferImageCopy rd={0,0,0,{1,0,0,1},{0,0,0},{64,64,1}}; CmdCopyImageToBuffer(C,im[0],VK_IMAGE_LAYOUT_TRANSFER_SRC_OPTIMAL,b[3],1,&rd); VkMemoryBarrier hb={VK_STRUCTURE_TYPE_MEMORY_BARRIER,0,VK_ACCESS_TRANSFER_WRITE_BIT,VK_ACCESS_HOST_READ_BIT}; CmdPipelineBarrier(C,VK_PIPELINE_STAGE_TRANSFER_BIT,VK_PIPELINE_STAGE_HOST_BIT,0,1,&hb,0,0,0,0); OK(EndCommandBuffer(C));
 VkFenceCreateInfo fi={VK_STRUCTURE_TYPE_FENCE_CREATE_INFO}; VkFence F; OK(CreateFence(D,&fi,0,&F)); VkSubmitInfo si={VK_STRUCTURE_TYPE_SUBMIT_INFO,0,0,0,0,1,&C};
 for(int k=0;k<30;k++){OK(QueueSubmit(Q,1,&si,F)); OK(WaitForFences(D,1,&F,1,5000000000ull)); OK(ResetFences(D,1,&F));}
 uint8_t*l=mapa[3]+(32*64+8)*4,*r=mapa[3]+(32*64+56)*4;
 int bien=l[0]>250&&abs(l[1]-128)<4&&l[2]<4&&r[0]<4&&r[1]<4&&r[2]>250; OK(DeviceWaitIdle(D));
 if(measuring&&bien){
  /* by hand only: what decides how the emulators load and present on this console */
  IF(EnumerateDeviceExtensionProperties) static const char*const want[]={"VK_EXT_extended_dynamic_state","VK_EXT_extended_dynamic_state2","VK_EXT_extended_dynamic_state3","VK_EXT_graphics_pipeline_library","VK_EXT_shader_object","VK_KHR_dynamic_rendering","VK_KHR_display","VK_KHR_external_memory_fd","VK_EXT_external_memory_dma_buf","VK_EXT_image_drm_format_modifier"};
  uint32_t ne=0; OK(EnumerateDeviceExtensionProperties(P,0,&ne,0)); VkExtensionProperties*e=calloc(ne+1,sizeof*e); OK(EnumerateDeviceExtensionProperties(P,0,&ne,e));
  for(size_t i=0;i<sizeof want/sizeof*want;i++){int has=0; for(uint32_t k=0;k<ne;k++)has|=!strcmp(e[k].extensionName,want[i]); printf("%-40s %s\n",want[i],has?"yes":"no");}
  free(e);
  /* pipelines of different state, so none is another one again */
  double t0=ms_now(); for(int i=1;i<=8;i++){ba.blendEnable=1; ba.srcColorBlendFactor=(VkBlendFactor)i; ba.dstColorBlendFactor=(VkBlendFactor)(9-i); VkPipeline q; OK(CreateGraphicsPipelines(D,0,1,&gp,0,&q));}
  printf("one small pipeline                       %.2f ms\n",(ms_now()-t0)/8);
  /* a 640x480 picture to memory the CPU reads, and the CPU's copy of it */
  VkImageCreateInfo x={VK_STRUCTURE_TYPE_IMAGE_CREATE_INFO,0,0,VK_IMAGE_TYPE_2D,VK_FORMAT_R8G8B8A8_UNORM,{640,480,1},1,1,1,VK_IMAGE_TILING_OPTIMAL,VK_IMAGE_USAGE_COLOR_ATTACHMENT_BIT|VK_IMAGE_USAGE_TRANSFER_SRC_BIT}; VkImage big; OK(CreateImage(D,&x,0,&big));
  VkMemoryRequirements q; GetImageMemoryRequirements(D,big,&q); VkMemoryAllocateInfo a={VK_STRUCTURE_TYPE_MEMORY_ALLOCATE_INFO,0,q.size,mt(q.memoryTypeBits,VK_MEMORY_PROPERTY_DEVICE_LOCAL_BIT)}; VkDeviceMemory m; OK(AllocateMemory(D,&a,0,&m)); OK(BindImageMemory(D,big,m,0));
  VkBufferCreateInfo y={VK_STRUCTURE_TYPE_BUFFER_CREATE_INFO,0,0,640*480*4,VK_BUFFER_USAGE_TRANSFER_DST_BIT}; VkBuffer to; OK(CreateBuffer(D,&y,0,&to)); GetBufferMemoryRequirements(D,to,&q);
  int hv=VK_MEMORY_PROPERTY_HOST_VISIBLE_BIT|VK_MEMORY_PROPERTY_HOST_COHERENT_BIT, ty=mt(q.memoryTypeBits,hv|VK_MEMORY_PROPERTY_HOST_CACHED_BIT), cached=ty>=0; if(!cached)ty=mt(q.memoryTypeBits,hv);
  a.allocationSize=q.size; a.memoryTypeIndex=ty; OK(AllocateMemory(D,&a,0,&m)); OK(BindBufferMemory(D,to,m,0)); void*from,*into=malloc(640*480*4); OK(MapMemory(D,m,0,VK_WHOLE_SIZE,0,&from)); memset(into,0,640*480*4);
  VkCommandBuffer C2; OK(AllocateCommandBuffers(D,&ca,&C2)); OK(BeginCommandBuffer(C2,&bg));
  VkImageMemoryBarrier ib={VK_STRUCTURE_TYPE_IMAGE_MEMORY_BARRIER,0,0,VK_ACCESS_TRANSFER_READ_BIT,VK_IMAGE_LAYOUT_UNDEFINED,VK_IMAGE_LAYOUT_TRANSFER_SRC_OPTIMAL,VK_QUEUE_FAMILY_IGNORED,VK_QUEUE_FAMILY_IGNORED,big,{1,0,1,0,1}}; CmdPipelineBarrier(C2,VK_PIPELINE_STAGE_TOP_OF_PIPE_BIT,VK_PIPELINE_STAGE_TRANSFER_BIT,0,0,0,0,0,1,&ib);
  VkBufferImageCopy c2={0,0,0,{1,0,0,1},{0,0,0},{640,480,1}}; CmdCopyImageToBuffer(C2,big,VK_IMAGE_LAYOUT_TRANSFER_SRC_OPTIMAL,to,1,&c2);
  VkMemoryBarrier h2={VK_STRUCTURE_TYPE_MEMORY_BARRIER,0,VK_ACCESS_TRANSFER_WRITE_BIT,VK_ACCESS_HOST_READ_BIT}; CmdPipelineBarrier(C2,VK_PIPELINE_STAGE_TRANSFER_BIT,VK_PIPELINE_STAGE_HOST_BIT,0,1,&h2,0,0,0,0); OK(EndCommandBuffer(C2));
  VkSubmitInfo s2={VK_STRUCTURE_TYPE_SUBMIT_INFO,0,0,0,0,1,&C2}; double g=0,c=0; for(int k=0;k<130;k++){double t1=ms_now(); OK(QueueSubmit(Q,1,&s2,F)); OK(WaitForFences(D,1,&F,1,5000000000ull)); double t2=ms_now(); OK(ResetFences(D,1,&F)); double t3=ms_now(); memcpy(into,from,640*480*4); if(k>=10){g+=t2-t1; c+=ms_now()-t3;}}
  printf("640x480 out of the GPU                   %.2f ms\n640x480 copied by the CPU (%s)%*s%.2f ms\n",g/120,cached?"cached":"uncached",cached?7:5,"",c/120); fflush(stdout); OK(DeviceWaitIdle(D));}
 DestroyDevice(D,0);  return bien?0:4;}

int main(int c,char**v){
 struct ptvk_driver d; char o[200]="",dir[512]; void*g; int r;
 memset(&d,0,sizeof d);
 if(c==6&&!strcmp(v[1],"--candidate")){
  alarm(5);
  snprintf(d.lib,sizeof d.lib,"%s",v[2]); snprintf(d.icd,sizeof d.icd,"%s",v[3]); snprintf(d.pre,sizeof d.pre,"%s",v[4]); d.direct=v[5][0]=='1';
  if(!(g=ptvk_open_driver(&d,0)))return 2;
  r=ptvk_probe(g,o,sizeof o); if(!r&&no_clip&&getenv("PTVK_ASK_N64"))r=6; /* it draws, but the N64 emulator has to have those (the app on Android) */
  printf("%s\nbuild %08x\n",o,build); fflush(stdout); _exit(r);
 }
 /* by hand: what this console has */
 ssize_t n=readlink("/proc/self/exe",dir,sizeof dir-1); if(n<0)return 1; dir[n]=0; *strrchr(dir,'/')=0;
 r=ptvk_find_driver(dir,&d,(void(*)(const char*))puts);
 if(r)printf("CHOSEN %s %s: %s\n",d.lib,d.icd,d.gpu); else puts("CHOSEN none");
 if(r&&c>1&&!strcmp(v[1],"--measure")&&(g=ptvk_open_driver(&d,0))){measuring=1; fflush(stdout); alarm(60); if(ptvk_probe(g,o,sizeof o))printf("not measured: %s\n",o);}
 return !r;}
