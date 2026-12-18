p = '/root/gbl/v07/src/gpsp/libretro/libretro.c'
s = open(p).read()
a = s.index('#ifdef GPSP_TWIN\n        if (getenv("PIXELTETHER_DEBUG"))')
b = s.index('        twin_requested = want_twin;\n')
s = s[:a] + s[b:]
anchor = '''        else
           rumble_mode = FEAT_AUTODETECT;
     }
   }
'''
add = '''#ifdef GPSP_TWIN
   else {
     /* Link Cable Mode can change while playing. The cable type stays as
      * chosen at load; only "Two local GBAs" is started or stopped here. */
     var.key   = "gpsp_serial";
     var.value = 0;
     if (!twin_is_shadow && environ_cb(RETRO_ENVIRONMENT_GET_VARIABLE, &var) && var.value)
     {
        bool want_twin = !strcmp(var.value, "mul_twin");
        if (twin_requested && !want_twin) {
           replica_stop("disabled by user");
           twin_host_close("disabled by user");
        }
        else if (want_twin && !twin_requested)
           replica_request_start();
        twin_requested = want_twin;
     }
   }
#endif
'''
assert s.count(anchor) == 1
s = s.replace(anchor, anchor + add)
open(p, 'w').write(s)
print('ok')
