"""Clean fork server. One child and one core, no subprocess or external learner."""
import os,sys,ctypes as C,resource,signal,time,json,errno,gc
import study
from solver import encode,attempt,digest
lib=C.CDLL("libseccomp.so.2")
lib.seccomp_init.restype=C.c_void_p
lib.seccomp_rule_add.argtypes=[C.c_void_p,C.c_uint32,C.c_int,C.c_uint]
lib.seccomp_load.argtypes=[C.c_void_p]
def isolate():
    ctx=lib.seccomp_init(0x7fff0000)
    for name in 'open openat openat2 creat socket connect socketpair fork vfork clone clone3 execve execveat ptrace process_vm_readv process_vm_writev'.split():
        n=lib.seccomp_syscall_resolve_name(name.encode())
        if n>=0:assert lib.seccomp_rule_add(ctx,0x50000|errno.EPERM,n,0)==0
    assert lib.seccomp_load(ctx)==0
    try:os.open('/dev/null',os.O_RDONLY)
    except PermissionError:return
    raise RuntimeError('read barrier')
def emit(o):
    p=memoryview(encode(o)+b'\n')
    while p:p=p[os.write(1,p):]
def ack():
    if os.read(0,1)!=b'+':raise IOError('ack')
class Stop(Exception):pass
def os_cpu():
    return time.clock_gettime_ns(time.CLOCK_PROCESS_CPUTIME_ID)
def usage_ns():
    r=resource.getrusage(resource.RUSAGE_SELF)
    return round((r.ru_utime+r.ru_stime)*1e9)
def task():
    isolate()
    emit(['ready',os.getpid()])
    cfg=json.loads(sys.stdin.buffer.readline())
    arm,control,t,w,mem=cfg
    resource.setrlimit(resource.RLIMIT_AS,(mem,mem))
    emit(['input'])
    # Include data transfer from this request, but never startup or parent bookkeeping.
    u0=usage_ns();p0=time.process_time_ns();a=os_cpu();s=time.perf_counter_ns()
    def cpu():return os_cpu()-a
    def wall():return time.perf_counter_ns()-s
    def peak():return resource.getrusage(resource.RUSAGE_SELF).ru_maxrss*1024
    def guard():
        if cpu()>=t:raise Stop('cpu')
        if wall()>=w:raise Stop('wall')
        if peak()>=mem:raise Stop('memory')
    def lock(f):
        h=digest(f);emit(['fold',f,h]);ack()
        return h
    def point(e):
        emit(['offer',e]);ack()
        c=cpu();v=wall();r=peak()
        emit(['stamp',e['i'],c,v,r])
        if c>=t:raise Stop('cpu')
        if v>=w:raise Stop('wall')
        if r>=mem:raise Stop('memory')
        if e['i']!=12:guard()
    reason='complete';exc=None
    try:
        raw=sys.stdin.buffer.readline().rstrip(b'\n')
        attempt(raw,arm,control,lock,point,guard,cpu)
    except Stop as e:reason=str(e)
    except MemoryError:reason='memory'
    except Exception as e:
        reason='exception';exc=[type(e).__name__,str(e)]
        tb=e.__traceback__
        while tb:exc.append([tb.tb_frame.f_code.co_name,tb.tb_lineno]);tb=tb.tb_next
    emit(['done',reason,cpu(),wall(),peak(),exc,usage_ns()-u0,time.process_time_ns()-p0,getattr(study,'TRACE13',None)])
if __name__=='__main__':
    gc.collect();gc.freeze()
    while os.read(0,1)==b'!':
        pid=os.fork()
        if pid==0:
            try:task()
            except BaseException:os._exit(91)
            os._exit(0)
        _,status=os.waitpid(pid,0);emit(['reaped',status])
