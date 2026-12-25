import sys,unittest,tempfile,json,subprocess
from pathlib import Path
from unittest.mock import patch
import lettering as lt,engine

_FONT_A, _FONT_B = ('Arial', 'Times New Roman') if sys.platform == 'win32' else ('DejaVu Sans', 'DejaVu Serif')
_TTF_SAMPLE = Path(r'C:\Windows\Fonts\times.ttf') if sys.platform == 'win32' else Path('/usr/share/fonts/truetype/dejavu/DejaVuSerif.ttf')

class S2(unittest.TestCase):
    def setUp(self):
        self.p=json.loads(Path(__file__).with_name('S01E485').joinpath('session.json').read_text(encoding='utf8'))
        self.s=self.p['styles']['subtitle']
        self.s.update(font=_FONT_A,size=38)
    def test_s2_roundtrip(self):
        first=lt.preview(self.p,None,2900)
        self.s.update(font=_FONT_B)
        second=lt.preview(json.loads(json.dumps(self.p)),None,2900)
        self.assertNotEqual(first,second)
        self.s.update(size=65)
        self.assertNotEqual(second,lt.preview(self.p,None,2900))
        self.s.update(effect='Trượt lên')
        self.assertIn(r'\move(',lt.script(self.p,(1080,1920)))
    def test_real_mp4(self):
        with tempfile.TemporaryDirectory() as tmp:
            v=Path(tmp,'v.mp4')
            engine.ff(['-f','lavfi','-i','color=s=360x640:d=2','-c:v','libx264',str(v)])
            frames=[]
            for family in [_FONT_A,_FONT_B]:
                self.s['font']=family
                file=lt.export(self.p,v,Path(tmp,family+'.mp4'))
                frames.append(engine.ff(['-ss','1','-i',str(file),'-frames:v','1','-pix_fmt','gray','-f','rawvideo','pipe:1']))
            self.assertTrue(all(max(f)>180 for f in frames))
            self.assertNotEqual(*frames)
    def test_import(self):
        try:import fontTools
        except ImportError:self.skipTest('fontTools')
        font=_TTF_SAMPLE
        if not font.exists():self.skipTest('SampleFont')
        with tempfile.TemporaryDirectory() as tmp,patch.object(lt,'FONTDIR',Path(tmp)):
            self.s['font']=lt.add_font(font)
            self.assertEqual(self.s['font'],_FONT_B)
            self.assertTrue(lt.preview(self.p,None,1000))
    def test_translated_srt(self):
        p=engine.parse('1\n00:00:00,000 --> 00:00:02,000\nChờ tôi nhé!')
        lt.from_translated_srt(p)
        self.assertTrue(lt.enabled(p))
        p['rows'][0]['subtitle']='Đợi tôi!'
        self.assertEqual(p['rows'][0]['dub'],'Chờ tôi nhé!')
        self.assertEqual(lt.script(p,(720,1280)).count('Dialogue: '),1)
