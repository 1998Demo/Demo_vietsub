import json, unittest, tempfile, math, wave
from types import SimpleNamespace as NS
from pathlib import Path
from array import array
from unittest.mock import patch
import engine, dialogue, scan

class TestSync(unittest.TestCase):
    def setUp(self):
        root=Path(__file__).parent/'S01E485'
        self.p=json.loads((root/'session.json').read_text(encoding='utf8'))
        self.ref=engine.parse((root/'S01E485_ZH.srt').read_text(encoding='utf8'))['rows']
    def test_restore(self):
        self.assertEqual(len(self.ref),20)
        rows=self.p['rows']
        rows[:]=[r for r in rows if r['id'] not in (1,12,14)]
        missing=dialogue.compare(rows,self.ref)
        self.assertEqual([r['id'] for r,_ in missing],[1,12,14])
        for r,_ in missing:self.assertTrue(dialogue.insert(self.p,r))
        self.assertEqual(dialogue.compare(rows,self.ref),[])
        self.assertEqual(len(set(r['id'] for r in rows)),20)
    def test_dub_missing(self):
        self.p['rows'][11]['dub']=''
        with tempfile.TemporaryDirectory() as d, patch('engine.speech') as speech:
            with self.assertRaises(ValueError):engine.render(self.p,d,True,strict=True)
            speech.assert_not_called()
    def test_short_word(self):
        seg=NS(text='喂赤眉',words=[NS(word='喂',start=1,end=1.2),NS(word='赤眉',start=2,end=3)])
        self.assertEqual([r['source'] for r in scan.cues([seg])],['喂','赤眉'])
    def test_collision(self):
        self.p['rows']=self.p['rows'][:2]
        with tempfile.TemporaryDirectory() as d,patch('engine.speech',return_value=array('h',[800]*45000)):
            with self.assertRaisesRegex(ValueError,'Chưa xuất MP4'):engine.render(self.p,d,strict=True)
            self.assertFalse(list(Path(d).glob('*/Review.mp4')))
            self.assertTrue(list(Path(d).glob('*/Review.html')))
    def test_sync(self):
        with tempfile.TemporaryDirectory() as d:
            for r in self.p['rows']:
                with wave.open(str(Path(d)/("%04d.wav"%r['id'])),'wb') as f:
                    f.setparams((1,2,24000,0,'NONE',''))
                    f.writeframes(array('h',(int(3000*math.cos(i*.1)) for i in range(24*(r['end']-r['start'])))).tobytes())
            out=engine.render(self.p,d,strict=True,log=lambda s:None)
            rep=json.loads((out/'A1.json').read_text(encoding='utf8'))
            self.assertEqual(len(rep),20)
            self.assertTrue(all(abs(x['end_delta_ms'])<=1 for x in rep))
