"""Bounded Windows subprocess/Docker observer transport with explicit cleanup."""
import ctypes
from ctypes import wintypes
import hashlib
import json
import os
from pathlib import Path
import queue
import re
import subprocess
import sys
import threading
import time
import uuid

ROOT=Path(__file__).resolve().parents[1]
MARKER='--atelier-maintenance-observer'
BOOT="import sys,json,time;boot_enter=time.monotonic();exec(compile(json.loads(sys.stdin.readline(1048576)),'<ephemeral-maintenance-worker>','exec'),{'__name__':'__main__','_interpreter_boot_started':boot_enter})"
REGISTRY=set()

def redact(text):
    text=str(text)
    for value in REGISTRY:
        if len(value)>=8:text=text.replace(value,'<redacted>')
    text=re.sub(r'(?i)(bearer\s+)[^\s\"\x27,}]+',r'\1<redacted>',text)
    text=re.sub(r'(?i)((?:password|secret|api[_-]?key|token)\s*[\"\x27]?\s*[:=]\s*[\"\x27]?)[^\s\"\x27,;}]+',r'\1<redacted>',text)
    text=re.sub(r'([a-z][a-z0-9+.-]*://)[^/@\s]+:[^/@\s]+@',r'\1<redacted>@',text)
    return text

class Failure(Exception):
    def __init__(self,receipt):self.receipt=receipt;super().__init__(receipt.get('exception_class') or receipt.get('status','Maintenance failure'))

class WindowsJob:
    """Close kills only descendants of the exact spawned host process."""
    def __init__(self,process):
        self.handle=None
        if os.name!='nt':return
        class Basic(ctypes.Structure):
            _fields_=[('PerProcessUserTimeLimit',ctypes.c_longlong),('PerJobUserTimeLimit',ctypes.c_longlong),('LimitFlags',wintypes.DWORD),
                ('MinimumWorkingSetSize',ctypes.c_size_t),('MaximumWorkingSetSize',ctypes.c_size_t),('ActiveProcessLimit',wintypes.DWORD),('Affinity',ctypes.c_size_t),('PriorityClass',wintypes.DWORD),('SchedulingClass',wintypes.DWORD)]
        class IO(ctypes.Structure):_fields_=[(n,ctypes.c_ulonglong) for n in ('ReadOperationCount','WriteOperationCount','OtherOperationCount','ReadTransferCount','WriteTransferCount','OtherTransferCount')]
        class Extended(ctypes.Structure):_fields_=[('BasicLimitInformation',Basic),('IoInfo',IO),('ProcessMemoryLimit',ctypes.c_size_t),('JobMemoryLimit',ctypes.c_size_t),('PeakProcessMemoryUsed',ctypes.c_size_t),('PeakJobMemoryUsed',ctypes.c_size_t)]
        k=ctypes.WinDLL('kernel32',use_last_error=True)
        k.CreateJobObjectW.restype=wintypes.HANDLE;k.CreateJobObjectW.argtypes=[ctypes.c_void_p,wintypes.LPCWSTR]
        k.SetInformationJobObject.argtypes=[wintypes.HANDLE,ctypes.c_int,ctypes.c_void_p,wintypes.DWORD]
        k.AssignProcessToJobObject.argtypes=[wintypes.HANDLE,wintypes.HANDLE]
        k.CloseHandle.argtypes=[wintypes.HANDLE]
        handle=k.CreateJobObjectW(None,None);info=Extended();info.BasicLimitInformation.LimitFlags=0x2000
        if not handle or not k.SetInformationJobObject(handle,9,ctypes.byref(info),ctypes.sizeof(info)) or not k.AssignProcessToJobObject(handle,wintypes.HANDLE(int(process._handle))):
            if handle:k.CloseHandle(handle)
            process.kill();process.wait(timeout=3);raise OSError('Windows Job containment failed')
        self.handle=handle;self.kernel=k
    def close(self):
        if self.handle:self.kernel.CloseHandle(self.handle);self.handle=None

class Process:
    def __init__(self,args,operation,*,retain_stdout=False,protocol=False):
        self.operation=operation;self.start=time.monotonic();self.retain_stdout=retain_stdout;self.protocol=protocol
        self.buffers={'stdout':bytearray(),'stderr':bytearray()};self.total={'stdout':0,'stderr':0};self.events=queue.Queue(maxsize=4096);self.invalid=[]
        self.proc=subprocess.Popen(args,stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.PIPE,
            creationflags=subprocess.CREATE_NO_WINDOW if os.name=='nt' else 0,start_new_session=os.name!='nt')
        self.host_create_seconds=time.monotonic()-self.start
        self.job=WindowsJob(self.proc);self.threads=[];self.writers=[]
        for name in self.buffers:
            thread=threading.Thread(target=self._reader,args=(name,getattr(self.proc,name)),daemon=True);thread.start();self.threads.append(thread)
    def _reader(self,name,stream):
        pending=b''
        while True:
            body=stream.read1(4096)
            if not body:break
            self.total[name]+=len(body)
            if len(self.buffers[name])<8*1024*1024:self.buffers[name].extend(body[:8*1024*1024-len(self.buffers[name])])
            if name=='stdout' and self.protocol:
                pending+=body
                while b'\n' in pending:
                    line,pending=pending.split(b'\n',1)
                    try:event=json.loads(line)
                    except (ValueError,UnicodeError):
                        if len(self.invalid)<8:self.invalid.append(redact(line.decode(errors='replace'))[:256])
                        continue
                    try:self.events.put_nowait(event)
                    except queue.Full:
                        if len(self.invalid)<8:self.invalid.append('Protocol event bound exceeded')
                if len(pending)>2*1024*1024:
                    pending=b'';self.invalid.append('Protocol line bound exceeded')
    def write(self,body,timeout):
        errors=[]
        def writer():
            try:self.proc.stdin.write(body);self.proc.stdin.flush()
            except Exception as error:errors.append(error)
        thread=threading.Thread(target=writer,daemon=True);self.writers.append(thread);thread.start();thread.join(timeout)
        if thread.is_alive():raise TimeoutError('Host stdin delivery deadline')
        if errors:raise errors[0]
    def send(self,value,timeout=5):self.write((json.dumps(value,ensure_ascii=False)+'\n').encode(),timeout)
    def receive(self,timeout):
        deadline=time.monotonic()+timeout
        while time.monotonic()<deadline:
            try:return self.events.get(timeout=min(.1,max(.001,deadline-time.monotonic())))
            except queue.Empty:
                if self.proc.poll() is not None:
                    for thread in self.threads:thread.join(timeout=.2)
                    try:return self.events.get_nowait()
                    except queue.Empty:raise EOFError('Child exited without result')
        raise TimeoutError('Host result deadline')
    def finish(self,timeout=3):
        killed=False
        try:self.proc.wait(timeout=timeout)
        except subprocess.TimeoutExpired:self.proc.kill();self.proc.wait(timeout=3);killed=True
        self.job.close()
        for thread in self.threads:thread.join(timeout=2)
        for thread in self.writers:thread.join(timeout=2)
        for stream in (self.proc.stdin,self.proc.stdout,self.proc.stderr):
            if stream and not stream.closed:stream.close()
        return {'host_exited':self.proc.poll() is not None,'exit_code':self.proc.returncode,'host_killed':killed,'reader_threads_joined':not any(t.is_alive() for t in self.threads),'windows_job_closed':os.name=='nt','pipe_handles_closed':True}
    def receipt(self,status,**details):
        end=time.monotonic();out=bytes(self.buffers['stdout']);err=bytes(self.buffers['stderr'])
        return {'operation':self.operation,'start_monotonic':self.start,'end_monotonic':end,'elapsed':end-self.start,
            'status':status,'exit_code':self.proc.poll(),'stdout_bytes':self.total['stdout'],'stderr_bytes':self.total['stderr'],
            'host_process_create_seconds':self.host_create_seconds,
            'stdout':redact(out.decode(errors='replace')[-8192:]) if self.retain_stdout else '<structured output withheld; sanitized stage/result evidence retained>',
            'stderr':redact(err.decode(errors='replace')[-8192:]),'stdout_sha256':hashlib.sha256(out).hexdigest(),
            'output_overflow':any(v>8*1024*1024 for v in self.total.values()),'invalid_output':self.invalid,**details}

def run(args,operation,*,timeout,input_bytes=None,retain_stdout=False,with_stderr=False,retain_stderr=True):
    started=time.monotonic()
    try:process=Process(args,operation,retain_stdout=retain_stdout)
    except Exception as error:
        receipt={'operation':operation,'status':'FAIL','start_monotonic':started,'end_monotonic':time.monotonic(),'elapsed':time.monotonic()-started,'exit_code':None,
            'exception_class':type(error).__name__,'timeout_layer':'process_start','stdout':'','stderr':redact(str(error))[-8192:],
            'cleanup':{'not_started_or_terminated_during_containment':True}}
        return (b'',b'') if with_stderr else b'',receipt
    layer=None;exception=None
    try:
        if input_bytes:process.write(input_bytes,max(.001,timeout-(time.monotonic()-process.start)))
        process.proc.stdin.close();process.proc.wait(timeout=max(.001,timeout-(time.monotonic()-process.start)))
    except (subprocess.TimeoutExpired,TimeoutError):layer='host_command';exception='TimeoutExpired'
    except Exception as error:exception=type(error).__name__
    cleanup=process.finish(0 if exception else 3)
    status='PASS' if process.proc.returncode==0 and exception is None and not any(v>8*1024*1024 for v in process.total.values()) else 'FAIL'
    receipt=process.receipt(status,timeout_layer=layer,exception_class=exception or ('NonzeroExit' if process.proc.returncode else None),cleanup=cleanup)
    if not retain_stderr:receipt['stderr']='<raw application log suppressed; only allowlisted parsed events retained>'
    raw=(bytes(process.buffers['stdout']),bytes(process.buffers['stderr'])) if with_stderr else bytes(process.buffers['stdout'])
    return raw,receipt

CLEANUP=r'''
import json,os,signal,sys,time
from pathlib import Path
token=sys.argv[1];marker='--atelier-maintenance-observer';found=[]
def matches():
 result=[]
 for p in list(Path('/proc').iterdir())[:4096]:
  if not p.name.isdigit() or int(p.name)<=1:continue
  try:args=(p/'cmdline').read_bytes().split(b'\0')
  except (OSError,PermissionError):continue
  if marker.encode() in args and token.encode() in args:result.append(int(p.name))
 return result
found=matches()
for pid in found:
 try:os.kill(pid,signal.SIGTERM)
 except ProcessLookupError:pass
deadline=time.monotonic()+1
while matches() and time.monotonic()<deadline:time.sleep(.05)
for pid in matches():
 try:os.kill(pid,signal.SIGKILL)
 except ProcessLookupError:pass
deadline=time.monotonic()+1
while matches() and time.monotonic()<deadline:time.sleep(.05)
remaining=matches()
print(json.dumps({'found_owned_observers':found,'remaining_owned_observers':remaining,'verified':not remaining,'pid1_never_targeted':True}))
'''

class Observer:
    active=threading.Lock()
    def __init__(self,container,role,*,lifetime=195,boot_timeout=12,exclusive=True,record=lambda row:None,local=False,boot_delay=0):
        self.container=container;self.role=role;self.token=str(uuid.uuid4());self.record=record;self.closed=False;self.locked=False
        if exclusive:
            if not self.active.acquire(blocking=False):raise RuntimeError('A maintenance observer is already active')
            self.locked=True
        self.process=None;self.local=local
        try:
            args=([sys.executable,'-B','-u'] if local else ['docker','exec','-i',container,'python','-B','-u'])+['-c',BOOT,MARKER,self.token,str(lifetime),str(boot_delay)]
            self.process=Process(args,'observer_boot',protocol=True);boot_deadline=self.process.start+boot_timeout
            self.process.send((ROOT/'scripts/atelier_maintenance_worker.py').read_text(encoding='utf-8'),max(.001,boot_deadline-time.monotonic()))
            self.hello=self.process.receive(max(.001,boot_deadline-time.monotonic()))
            if self.hello.get('event')!='hello' or self.hello.get('token')!=self.token:raise ValueError('Invalid worker handshake')
            self.record(self.process.receipt('PASS',stage='observer_boot',child_hello=self.hello,timeout_layer=None,exception_class=None))
        except Exception as error:
            if self.process:self.record(self.process.receipt('FAIL',stage='observer_boot',exception_class=type(error).__name__,timeout_layer='observer_boot' if isinstance(error,TimeoutError) else None))
            else:self.record({'operation':'observer_boot','status':'FAIL','exit_code':None,'exception_class':type(error).__name__,'timeout_layer':'process_start','stderr':redact(str(error))[-8192:],'cleanup':'Exact observer token cleanup follows'})
            self.close();raise
    def request(self,operation,*,hard_seconds,host_seconds=None,**command):
        request_id=str(uuid.uuid4());start=time.monotonic();events=[];result=None;exception=None;layer=None
        host_seconds=host_seconds if host_seconds is not None else hard_seconds+5
        try:
            deadline=start+host_seconds
            self.process.send({'operation':operation,'request_id':request_id,'role':self.role,'hard_seconds':hard_seconds,**command},host_seconds)
            while time.monotonic()<deadline:
                event=self.process.receive(max(.001,deadline-time.monotonic()));events.append(event)
                if event.get('request_id')==request_id and event.get('event')=='result':result=event;break
                if event.get('event') in ('operation_timeout','worker_deadline'):layer=event.get('timeout_layer');raise TimeoutError('Child deadline')
            if result is None:raise TimeoutError('Host result deadline')
            if self.process.invalid:raise ValueError('Invalid worker output')
        except Exception as error:
            exception=type(error).__name__
            if layer is None and isinstance(error,TimeoutError):layer='host_result'
            if layer=='child_operation':
                try:self.process.proc.wait(timeout=.5)
                except subprocess.TimeoutExpired:pass
        receipt=self.process.receipt('PASS' if result and result.get('status')=='PASS' and not exception else 'FAIL',
            operation=operation,request_id=request_id,command_start_monotonic=start,command_end_monotonic=time.monotonic(),command_elapsed=time.monotonic()-start,
            stages=[e for e in events if e.get('event') not in ('python_stdout','result')],
            exception_class=exception or (result or {}).get('exception_class'),timeout_layer=layer,
            child_result=result,observer_token=self.token,child_pid=self.hello.get('pid'),cleanup='Observer remains owned until context close')
        self.record(receipt)
        if receipt['status']!='PASS':raise Failure(receipt)
        return result['result']
    def close(self):
        if self.closed:return
        self.closed=True;host={};remote={}
        try:
            if self.process:
                if self.process.proc.poll() is None:
                    try:
                        if not any(t.is_alive() for t in self.process.writers):self.process.send({'operation':'close','request_id':str(uuid.uuid4()),'hard_seconds':2},timeout=.25)
                    except (OSError,ValueError,TimeoutError):pass
                host=self.process.finish(3)
            if self.local:
                receipt={'status':'PASS','operation':'observer_cleanup'};remote={'verified':host.get('host_exited',True),'remaining_owned_observers':[],'local_fixture':True}
            else:
                raw,receipt=run(['docker','exec',self.container,'python','-B','-c',CLEANUP,self.token],'observer_cleanup',timeout=6)
                try:remote=json.loads(raw.splitlines()[-1])
                except (ValueError,IndexError):remote={'verified':False,'exception_class':'InvalidCleanupOutput'}
            self.record({**receipt,'stage':'cleanup','host_cleanup':host,'remote_cleanup':remote,'observer_token':self.token})
            if receipt['status']!='PASS' or not remote.get('verified'):raise Failure({**receipt,'exception_class':'ChildCleanupUnverified','remote_cleanup':remote})
        finally:
            if self.locked:self.active.release();self.locked=False
    def __enter__(self):return self
    def __exit__(self,*args):self.close()
