"""gpSP: free the 416 KiB hash scratch buffer (and the saved official BIOS) in retro_deinit.
They were function/file statics allocated once and never freed: the hidden copy is
deinit'ed every session, so each session leaked GBA_STATE_MEM_SIZE (100-cycle campaign:
~420 KiB RSS per cycle)."""
p = '/root/gbl/v07/src/gpsp/libretro/libretro.c'
s = open(p).read()
if 'twin_hash_scratch' in s:
    print('already'); raise SystemExit
def rep(old, new):
    global s
    assert s.count(old) == 1, old[:60]
    s = s.replace(old, new)

rep('''uint64_t retro_gpsp_twin_hash(void)
{
   static u8 *scratch = NULL;''', '''static u8 *twin_hash_scratch;      /* freed in retro_deinit */

uint64_t retro_gpsp_twin_hash(void)
{
   u8 *scratch = twin_hash_scratch;''')
rep('''   if (!scratch && !(scratch = (u8 *)malloc(GBA_STATE_MEM_SIZE)))
      return 0;''', '''   if (!scratch && !(scratch = twin_hash_scratch = (u8 *)malloc(GBA_STATE_MEM_SIZE)))
      return 0;''')
rep('''   audio_sample_buffer       = NULL;
   audio_samples_per_frame   = 0.0f;
   audio_samples_accumulator = 0.0f;
}''', '''   audio_sample_buffer       = NULL;
   audio_samples_per_frame   = 0.0f;
   audio_samples_accumulator = 0.0f;

   /* PixelTether: the hidden copy is deinit'ed every session */
   free(twin_hash_scratch);
   twin_hash_scratch = NULL;
   pt_free_saved_bios();
}''')
rep('void retro_deinit(void)\n', 'static void pt_free_saved_bios(void);\nvoid retro_deinit(void)\n')
rep('static u8 *saved_bios = NULL;\n', '''static u8 *saved_bios = NULL;
static void pt_free_saved_bios(void)
{
   free(saved_bios);
   saved_bios = NULL;
}
''')
open(p, 'w').write(s)
print('ok')
