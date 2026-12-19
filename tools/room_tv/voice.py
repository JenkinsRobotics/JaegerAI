"""One local comment via the physical speaker. No audio files."""
import os, sys
os.environ['HF_HUB_OFFLINE']='1'
os.environ['TRANSFORMERS_OFFLINE']='1'
import numpy as np
import sounddevice as sd
from kokoro import KPipeline
from scipy.signal import resample_poly


def main():
    line=sys.stdin.read(130).strip()
    if not line:return
    pipe=KPipeline(lang_code='a',repo_id='hexgrad/Kokoro-82M')
    raw=np.concatenate([np.asarray(c.audio) for c in pipe(line,voice='af_heart') if c.audio is not None])
    device=next(i for i,d in enumerate(sd.query_devices()) if d['name']=='Mac Studio Speakers' and d['max_output_channels'])
    data=np.clip(resample_poly(raw,2,1)*1.3,-.91,.91).astype('float32')
    assert np.std(data)>.002
    sd.play(data,48000,device=device,blocking=True)
    print('played',len(data))

if __name__=='__main__':main()
