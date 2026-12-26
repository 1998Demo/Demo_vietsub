import unittest,tempfile,shutil,wave
from array import array
from pathlib import Path
import studio_core as C
class Adjustments(unittest.TestCase):
 def test_text(self):
    c=C.clip('S2',0,2000,'Căn phải')
    c['style'].update(anchor=6,spacing=4,alpha=50)
    doc=C.ass(dict(clips=[c],hidden=[],w=720,h=1280))
    self.assertIn(r'\alpha&H80&',doc)
    self.assertIn(',100,100,4,0,1,3,1,6,',doc)
 def test_default(self):
    self.assertEqual(C.transform(C.clip('V1',0,500),320,180),'')
 @unittest.skipUnless(shutil.which('ffmpeg'),'FFmpeg')
 def test_filters(self):
    with tempfile.TemporaryDirectory() as d:
        p=str(Path(d,'input.mp4'));out=str(Path(d,'render.mp4'))
        C.L.run(C.base()+['-f','lavfi','-i','testsrc2=s=320x180:r=25:d=2','-f','lavfi','-i','sine=frequency=440:duration=2','-c:v','libx264','-c:a','aac',p])
        m=C.new(p);v=C.subtitles(m,'V1')[0];a=C.subtitles(m,'A2')[0]
        v.update(zoom=132,panx=65,mirror=True,light=8,sat=0)
        a.update(fadein=500,fadeout=500)
        m['clips'].append(C.clip('C1',0,1000,blur=True,sigma=22))
        C.export(m,out)
        frame=C.L.run(C.base()+['-i',out,'-frames:v','1','-pix_fmt','rgb24','-f','rawvideo','-'])
        self.assertLess(max(abs(a-b) for a,b in zip(frame[0::3],frame[1::3])),6)
        with wave.open(str(C.mix(m,d)),'rb') as f:
            data=array('h',f.readframes(f.getnframes()))
            def level(p):return sum(abs(x) for x in data[p:p+2400])
            self.assertLess(max(level(0),level(len(data)-2400)),level(len(data)//2)*.25)
