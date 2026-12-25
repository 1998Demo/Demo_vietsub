import sys,unittest,tempfile,copy,json
from pathlib import Path
import lettering as L
import engine
from test_engine import fixture

_FONT_A, _FONT_B = ('Arial', 'Times New Roman') if sys.platform == 'win32' else ('DejaVu Sans', 'DejaVu Serif')

class TextTests(unittest.TestCase):
    def setUp(self):
        self.p={'title':{'title':'Chờ anh chút!','start':500,'end':2000},'styles':{'title':{'enabled':True,'font':_FONT_A,'y':50}}}
    def test_effects(self):
        results=set()
        for fx in L.EFFECTS:
            self.p['styles']['title']['effect']=fx
            results.add(L.preview(self.p,None,600))
        self.assertEqual(len(results),6)
    def test_dimensions_font(self):
        a=L.preview(self.p,None,800)
        self.p['styles']['title']['font']=_FONT_B
        b=L.preview(self.p,None,800)
        self.assertNotEqual(a,b)
        self.p['styles']['title']['size']=100
        c=L.preview(self.p,None,800)
        self.assertNotEqual(b,c)
    def test_mp4(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)
            v=p/'nguồn [01].mp4'
            engine.ff(['-f','lavfi','-i','color=s=360x640:d=3','-f','lavfi','-i','sine=duration=3','-c:v','libx264','-c:a','aac',str(v)])
            target=L.export(self.p,v,p/'text.mp4')
            def peak(file,t):
                data=engine.ff(['-ss',str(t),'-i',str(file),'-frames:v','1','-pix_fmt','gray','-f','rawvideo','pipe:1'])
                return max(data)
            self.assertLess(peak(target,.2),10)
            self.assertGreater(peak(target,1),180)
            self.assertLess(peak(target,2.5),10)
            engine.ff(['-i',str(target),'-map','0:a','-f','null','-'])
            with self.assertRaises(FileExistsError):L.export(self.p,v,target)
    def test_combined(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)
            project=fixture(p)
            project.update(self.p)
            project['styles']['subtitle']={'enabled':True,'size':64}
            v=p/'v.mp4'
            engine.ff(['-f','lavfi','-i','color=s=640x360:d=4','-c:v','libx264',str(v)])
            out=engine.render(project,p,video=v)
            self.assertTrue((out/'Review.mp4').is_file())
            data=json.loads((out/'session.json').read_text(encoding='utf8'))
            self.assertEqual(data['styles'],project['styles'])
            self.assertIn('Chờ anh chút.',(out/'S2.srt').read_text(encoding='utf8'))
    def test_styles(self):
        self.p['styles']['title']['font']='Test,Injected'
        with self.assertRaises(ValueError):L.script(self.p,(720,1280))
        self.p['styles']['title']['enabled']=False
        self.assertFalse(L.enabled(self.p))
