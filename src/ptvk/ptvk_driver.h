/* ptvk: finds the Vulkan driver of whatever console or phone this runs on. GPL-2.0-or-later. */
#ifndef PTVK_DRIVER_H
#define PTVK_DRIVER_H
#include <stddef.h>
struct ptvk_driver {
	char lib[512];		/* what to dlopen: a Vulkan loader, or a driver by itself */
	char icd[512];		/* the driver a loader must use ("" = the loader's own choice) */
	char pre[512];		/* library the driver needs loaded before it ("" = none) */
	char gpu[128];		/* what the probe saw */
	unsigned build;		/* which build of the driver, whatever the file is called; 0: not known */
	int direct;		/* lib is the driver itself: no loader in between */
	int system;		/* the frontend would find the same driver by itself */
};
/* Tries the candidates in order, each in its own process, and keeps the first that draws right.
 * dir: the folder with ptvk_probe (the cores have it inside: NULL). Returns 1 and fills d, or 0. */
int ptvk_find_driver(const char *dir, struct ptvk_driver *d, void (*log)(const char *));
/* Opens it in this process. Returns vkGetInstanceProcAddr, or NULL. */
void *ptvk_open_driver(const struct ptvk_driver *d, void (*log)(const char *));
/* 0 = draws right, 2 = does not load, 3 = a call failed, 4 = wrong picture, 5 = drawn by the processor.
 * One line of what it saw goes to out. */
int ptvk_probe(void *gipa, char *out, size_t n);
#endif
