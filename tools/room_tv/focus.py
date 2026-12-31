import math, json, subprocess, time, urllib.request as u
from pathlib import Path
import cv2
from jaeger_droid.person_overlay import RtDetrObjectDetector, resolve_rtdetr_model_source
from jaeger_droid.host_droid import HostDroidEmbodiment


def path_to(start,end):
    if not -98<=end<=98: raise ValueError('outside sweep')
    n=max(1,math.ceil(abs(start-end)/12))
    return [round(start+(end-start)*i/n,1) for i in range(1,n+1)]


def speakable(line,confirmed,elapsed):
    return bool(confirmed and elapsed>=100 and 5<=len(line)<=105 and line.upper().strip(' .') not in ('NONE','SILENCE','NO_SCREEN') and 'http' not in line.lower())


def detector():
    src = resolve_rtdetr_model_source()
    return RtDetrObjectDetector(src, conf_threshold=.18) if src is not None else None


def boxes(det,im):
    return [(r['confidence'],r['bbox']) for r in det.detect(im) if r['label']=='tv']


# Measured Link 2 / linkcam coordinate convention on this installation.
def to_device(horizontal,vertical):
    return vertical,horizontal


def from_device(pan_units,tilt_units):
    return tilt_units/3600,pan_units/3600


def pose():
    r=json.loads(subprocess.check_output([str(Path.home()/'.jaeger/droid/bin/droid-ptz'),'info'],timeout=3))
    if not r['ok']:raise RuntimeError('No hardware feedback')
    return from_device(r['pan'],r['tilt'])


def check():
    d=json.load(u.urlopen('http://127.0.0.1:33418/v1/droid/status',timeout=3))
    if not (d['motion_armed'] and d['motion_enabled'] and d['awake'] and not any(d[k] for k in ('paused','sleeping','estop_latched','estop_active','scanning'))):raise RuntimeError('Motion unavailable')
    return d


class GatewayLatch:
    def __init__(self):
        d=check();self.boot_id=d['boot_id'];self.epoch=d['arm_epoch']
    @property
    def armed(self):
        d=check()
        return d['boot_id']==self.boot_id and self.epoch==d['arm_epoch']
    @property
    def engaged(self):return not self.armed


class RoomDroid(HostDroidEmbodiment):
    def _run_droid_ptz(self,cmd):
        if cmd[1]!='abs' or not self.motion_armed:return False
        p,t=[int(x)/3600 for x in cmd[2:]]
        a,b=pose()
        if abs(p)>110 or abs(t)>85 or abs(a-p)>16 or abs(b-t)>12:return False
        dev=Path.home()/'.jaeger/droid/bin/linkcam-cli'
        return subprocess.run([str(dev),'set',*map(str,to_device(p,t))],capture_output=True,timeout=3).returncode==0


def move(target,tilt=0,abort=lambda: False):
    body=RoomDroid(estop_latch=GatewayLatch(),require_explicit_arm=True)
    start,y=pose()
    if abs(tilt)>20 or abs(y)>85:raise ValueError('tilt limit')
    steps=path_to(start,target)
    steps=[start]*max(0,math.ceil(abs(tilt-y)/7)-len(steps))+steps
    for p in steps:
        if abort():raise RuntimeError("session ended")
        check()
        y+=max(-7,min(7,tilt-y))
        r=body.act('look_at',dict(pan_deg=p,tilt_deg=y,zoom=1))
        if not r.get('hardware_dispatched'):raise RuntimeError('No dispatch')
        time.sleep(1)
        actual=pose()
        if abs(actual[0]-p)>5 or abs(actual[1]-y)>5:raise RuntimeError(('Pan mismatch',p,actual))
    return pose()


def sweep():
    check()
    assert '[0] Insta360 Link 2\n' in subprocess.run(['ffmpeg','-hide_banner','-f','avfoundation','-list_devices','true','-i',''],capture_output=True,timeout=6).stderr.decode().split('AVFoundation audio devices')[0]
    det=detector();cam=cv2.VideoCapture(0,cv2.CAP_AVFOUNDATION)
    assert cam.read()[0]
    time.sleep(2)
    try:
        for angle in [0,32,64,96,-32,-64,-96]:
            move(angle)
            time.sleep(.55)
            check()
            seen=[]
            for i in range(4):
                ok,im=cam.read()
                if not ok: raise RuntimeError('Missing frame')
                im=cv2.resize(im,(960,540))
                hits=boxes(det,im)
                if i and hits:seen.extend(hits)
                time.sleep(.24)
            print('pan',pose(),'TV boxes',seen,flush=True)
            if len(seen)>=2 and max(x[0] for x in seen)>.7 and any(b[2]>220 and 1.3<b[2]/b[3]<2.15 for s,b in seen):break
    finally:cam.release()

if __name__=='__main__':sweep()