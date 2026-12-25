"""Optional independent ASR pass. Requires an existing local faster-whisper model."""
from pathlib import Path
import argparse
import engine

def main():
    p=argparse.ArgumentParser()
    p.add_argument('video',type=Path)
    p.add_argument('local_model',type=Path)
    p.add_argument('output',type=Path)
    p.add_argument('--language',default='zh')
    args=p.parse_args()
    if not args.local_model.is_dir():p.error('Cần thư mục model faster-whisper cục bộ')
    if args.output.exists():p.error('Chọn tên tệp mới')
    from faster_whisper import WhisperModel
    model=WhisperModel(str(args.local_model),device='cpu',compute_type='int8',local_files_only=True)
    segments,_=model.transcribe(str(args.video),language=args.language,beam_size=5,
                                vad_filter=False,condition_on_previous_text=False)
    rows=[]
    for s in segments:
        a,b=round(s.start*1000),round(s.end*1000)
        if a>=0 and b>a and s.text.strip():
            rows.append(dict(start=a,end=b,source=s.text.strip()))
    if not rows:raise ValueError('Không có lời nhận dạng')
    with args.output.open('x',encoding='utf-8') as dest:
        for i,r in enumerate(rows,1):
            dest.write(f"{i}\n{engine.stamp(r['start'])} --> {engine.stamp(r['end'])}\n{r['source']}\n\n")
if __name__=='__main__':main()
