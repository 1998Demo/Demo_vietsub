import unittest, tempfile, shutil
from pathlib import Path
import studio_core as C

class StudioTest(unittest.TestCase):
 def test_reply(self):
    j={'items':[{'id':'a','translated_text':'Chào anh!'}, {'id':'b','translated_text':'{"items":[]}'}, {'id':'c','translated_text':'Ba'}]}
    self.assertEqual(C.collect(j,['a','b']),{'a':('Chào anh!','Chào anh!')})
    j['items'].append(j['items'][0])
    self.assertEqual(C.collect(j,['a']),{})
 def test_pairs(self):
    a,b=C.rows(dict(rows=[dict(start=10,end=1000,source='Hello',subtitle='Chào',manual=True)]))
    self.assertEqual(a['pair'],b['pair'])
    self.assertNotEqual(a['id'],b['id'])
    self.assertTrue(b['manual'])
    doc=C.ass(dict(w=540,h=960,clips=[b],hidden=[]))
    self.assertIn("\n[V4+ Styles]\n",doc)
    self.assertIn("Style: s0,Arial,48,",doc)
 @unittest.skipUnless(shutil.which('ffmpeg') and shutil.which('ffprobe'),'ffmpeg')
 def test_render(self):
    with tempfile.TemporaryDirectory() as d:
        p,q,r=[str(Path(d,x+'.mp4')) for x in 'pqr']
        C.L.run(C.base()+['-f','lavfi','-i','color=red:s=320x180:r=30:d=2','-f','lavfi','-i','sine=frequency=500:duration=2','-c:v','libx264','-c:a','aac',p])
        m=C.new(p);m['clips'][0]['b']=500
        m['clips']+=[C.clip('V1',1200,2000,offset=300),C.clip('S2',100,400,'Chào em'),C.clip('C1',0,300,blur=True)]
        self.assertTrue(C.export(m,q)['audio'])
        for t,red in [('.2',True),('.8',False),('1.6',True)]:
            frame=C.L.run(C.base()+['-ss',str(float(t)),'-i',q,'-frames:v','1','-pix_fmt','rgb24','-f','rawvideo','-'])
            self.assertEqual(frame[0]>180,red)
        C.join([p,q],r)
        self.assertLess(abs(C.probe(r)['dur']-4000),100)
 @unittest.skipUnless(shutil.which('ffmpeg'),'ffmpeg')
 def test_audio_cache(self):
    from unittest.mock import patch
    with tempfile.TemporaryDirectory() as d:
        def fake(k,jobs,out,log):
            for j in jobs:shutil.copyfile(Path(__file__).parent/'example/0001.wav',out/('%04d.wav'%j['id']))
        with patch.object(C.channels,'generate',side_effect=fake) as backend:
            for sub in ['first','second']:
                a=C.tts([C.clip('S2',100,1400,'Chào em',pair='pair')],'piper','voice',Path(d,sub),lambda _:None)
                self.assertEqual(a[0]['pair'],'pair')
                self.assertTrue(Path(a[0]['file']).exists())
            self.assertEqual(backend.call_count,1)
