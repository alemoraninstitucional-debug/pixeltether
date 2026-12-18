cmake_minimum_required(VERSION 3.22.1)
project(pthost_jni C ASM)

# src/pt_host (portable link server) next to src/android
set(PTH ${CMAKE_SOURCE_DIR}/../../../../../pt_host)

add_library(pthost_jni SHARED
  pthost_jni.c frontend_jni.c netlink_jni.c
  ${PTH}/adapters/libretro/pt_frontend.c ${PTH}/adapters/libretro/pt_netlink.c
  ${PTH}/src/crypto.c ${PTH}/src/pair.c ${PTH}/src/proto.c ${PTH}/src/coro.c ${PTH}/src/coro_switch.S
  ${PTH}/src/linked.c ${PTH}/src/server.c ${PTH}/src/trust.c
  ${PTH}/adapters/libretro/pth_libretro.c)
target_include_directories(pthost_jni PRIVATE ${PTH}/include ${PTH}/adapters/libretro)
target_compile_options(pthost_jni PRIVATE -O2 -Wall -Wno-unused-parameter -std=gnu11)
target_link_options(pthost_jni PRIVATE -Wl,-z,max-page-size=16384)
target_link_libraries(pthost_jni dl log android)
