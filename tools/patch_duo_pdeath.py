p = '/root/gbl/v07/tests/pt_duo.c'
s = open(p).read()
if 'PR_SET_PDEATHSIG' not in s:
    s = s.replace('#include <sys/wait.h>\n', '#include <sys/wait.h>\n#include <sys/prctl.h>\n#include <signal.h>\n', 1)
    old = '    if (child == 0) {                      /* console B process */\n'
    assert s.count(old) == 1
    s = s.replace(old, old + '      prctl(PR_SET_PDEATHSIG, SIGKILL);    /* never outlive console A */\n')
open(p, 'w').write(s)
print('ok')
