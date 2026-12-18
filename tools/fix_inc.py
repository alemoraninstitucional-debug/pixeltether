p = '/root/gbl/v07/src/gpsp/libretro/twin_host.c'
s = open(p).read()
if '#include <unistd.h>' not in s:
    s = s.replace('#include <link.h>\n', '#include <link.h>\n#include <unistd.h>\n', 1)
open(p, 'w').write(s)
print('ok')
