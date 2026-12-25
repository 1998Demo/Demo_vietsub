import argparse,json
from pathlib import Path
import engine
if __name__=='__main__':
    a=argparse.ArgumentParser()
    a.add_argument('session',type=Path)
    a.add_argument('--video',type=Path)
    a.add_argument('--translate',action='store_true',help='Send subtitle text and context to paid API')
    a.add_argument('--tts',action='store_true',help='Send dubbing text to paid API')
    a.add_argument('--folder',type=Path,help='WAV and export directory')
    a.add_argument('--frames',action='store_true',help='Send sampled frames to paid API during review')
    args=a.parse_args()
    if args.frames and not (args.translate and args.video):
        a.error('--frames requires --translate --video FILE')
    project=json.loads(args.session.read_text(encoding='utf-8-sig'))
    if args.translate:
        from review import detailed
        detailed(project,args.video if args.frames else None)
    print(engine.render(project,args.folder or args.session.parent,args.tts,args.video))
