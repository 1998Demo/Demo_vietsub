"""Manual smoke test on a real local Ollama installation."""
import sys
import threading
import qwen_local as q
from studio_core import clip

if __name__ == '__main__':
    model = sys.argv[1] if len(sys.argv)>1 else 'qwen3:8b'
    lines = ['哥哥，你去哪儿？', '我去买菜。', '等等我！']
    scene = dict(clips=[clip('S1',i*2000,(i+1)*2000,t,pair=str(i)) for i,t in enumerate(lines)])
    result = q.translate(scene,model,'Hai anh em',threading.Event(),print)
    for i,line in enumerate(lines,1):
        print(i,line,'->',result[i][0])
