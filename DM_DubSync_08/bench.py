"""Run with python bench.py [path-to-version]. No API or real speech involved."""
from pathlib import Path
from array import array
import sys, tempfile, math, time, wave, json, statistics, subprocess
if len(sys.argv)>1:
    sys.path.insert(0,str(Path(sys.argv[1]).resolve()))
import engine as e

def generate(folder):
    rows=[]
    ratios=[.74,.84,.90,.94,.98,1,1.02,1.05,1.08,1.10,1.18,1.30]
    for i,scale in enumerate(ratios*2):
        target=920 if i<12 else 1740
        a=250+i*2500
        rows.append(dict(id=i+1,start=a,end=a+target,source='测量',subtitle='Đo',dub='Đo',speaker='A'))
        samples=array('h',[0]*1200)
        freq=170+17*i
        for n in range(round(target*24*scale)):
            t=n/24000
            samples.append(int(9000*math.sin(2*math.pi*freq*t)*(.57+.40*math.cos(25*t))))
        samples.extend([0]*1680)
        with wave.open(str(folder/f'{i+1:04}.wav'),'wb') as f:
            f.setparams((1,2,24000,0,'NONE',''))
            f.writeframes(samples.tobytes())
    return dict(rows=rows)

def bench():
    runs=[]
    with tempfile.TemporaryDirectory() as d:
        folder=Path(d)
        project=generate(folder)
        for rep in range(3):
            start=time.perf_counter()
            out=e.render(project,folder,log=lambda s:None)
            runs.append(round(time.perf_counter()-start,3))
            rows=json.loads((out/'A1.json').read_text(encoding='utf-8'))
            offsets=[]
            with wave.open(str(out/'A1.wav')) as f:
                for r in rows:
                    f.setpos(r['start_ms']*24)
                    signal=array('h',f.readframes(4800))
                    offsets.append(next(i for i,x in enumerate(signal) if abs(x)>90)/24)
            errors=[abs(r['end_delta_ms']) for r in rows]
    return dict(python=sys.version.split()[0],ffmpeg=subprocess.check_output(['ffmpeg','-version']).decode().splitlines()[0],
        runs_sec=runs,median_sec=statistics.median(runs),n=len(rows),mean_abs_end_ms=round(statistics.mean(errors),2),
        median_abs_end_ms=statistics.median(errors),max_abs_end_ms=max(errors),within_120_ms=sum(x<=120 for x in errors),
        max_onset_delay_ms=round(max(offsets),2),errors_ms=errors)

if __name__=='__main__':print(json.dumps(bench(),indent=2))
