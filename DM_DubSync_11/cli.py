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
    a.add_argument('--glossary',type=Path,help='JSON dictionary mapping source terms to Vietnamese')
    a.add_argument('--text-only',type=Path,help='Save translated session to a NEW JSON file and stop before audio')
    a.add_argument('--local',choices=['piper','kokoro','vieneu'])
    args=a.parse_args()
    if args.local and (args.tts or args.text_only):a.error('Use --local alone for synthesis')
    if args.text_only and args.tts:a.error('--text-only cannot be combined with --tts')
    if args.text_only and args.text_only.exists():a.error('Choose a new JSON filename')
    if args.frames and not (args.translate and args.video):
        a.error('--frames requires --translate --video FILE')
    project=json.loads(args.session.read_text(encoding='utf-8-sig'))
    if args.glossary:
        project['glossary']=json.loads(args.glossary.read_text(encoding='utf-8-sig'))
    if args.translate:
        from review import detailed
        detailed(project,args.video if args.frames else None)
    if args.text_only:
        with args.text_only.open('x',encoding='utf-8') as f:
            json.dump(project,f,ensure_ascii=False,indent=2)
        raise SystemExit(0)
    if args.local:
        import channels
        print(channels.render(project,args.local,args.folder or args.session.parent,args.video))
        raise SystemExit(0)
    print(engine.render(project,args.folder or args.session.parent,args.tts,args.video,strict=True))
