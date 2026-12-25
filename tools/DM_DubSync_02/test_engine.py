import unittest, tempfile, json, wave, math, subprocess
from array import array
from pathlib import Path
import engine as e

def fixture(p):
    project=e.parse('1\n00:00:00,300 --> 00:00:01,300\n等一下\n\n2\n00:00:02,100 --> 00:00:03,100\n怎么了？')
    project.update(context='Hai anh em ruột',relations={'A>B':'anh gọi em','B>A':'em gọi anh'},voices={'A':'onyx','B':'nova'})
    for r,text,n in zip(project['rows'],['Chờ anh chút.','Sao thế anh?'],[1.5,1.04]):
        i=r['id']
        if i==2:r.update(speaker='B',listener='A')
        r.update(subtitle=text,dub=text)
        samples=array('h',(int(4000*math.sin(2*math.pi*330*i*j/24000)) for j in range(int(24000*n))))
        with wave.open(str(p/f'{i:04}.wav'),'wb') as f:
            f.setparams((1,2,24000,0,'NONE',''))
            f.writeframes(samples.tobytes())
    return project

class Tests(unittest.TestCase):
    def test_audio(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)
            x=fixture(p)
            x['rows'][1].update(mouth_start=2200,mouth_end=3200)
            video=p/'test.mp4'
            e.ff(['-f','lavfi','-i','color=s=160x90:d=4','-c:v','mpeg4',str(video)])
            out=e.render(x,p,video=video)
            report=json.loads((out/'A1.json').read_text())
            self.assertTrue(report[0]['issues'])
            self.assertEqual(report[1]['start_ms'],2200)
            with wave.open(str(out/'A1.wav')) as f:
                self.assertEqual(f.getnframes(),96000)
                f.setpos(2100*24)
                self.assertFalse(any(f.readframes(100*24)))
                self.assertTrue(any(f.readframes(50*24)))
            self.assertIn('Chờ anh',(out/'S2.srt').read_text())
            self.assertIn('等一下',(out/'S1.srt').read_text())
            e.ff(['-i',str(out/'Review.mp4'),'-map','0:a','-f','null','-'])
    def test_translation(self):
        with tempfile.TemporaryDirectory() as d:
            p=fixture(Path(d))
            p['rows'][0]['manual']=True
            def mock(route,body):
                self.assertEqual(json.loads(body['messages'][1]['content'])['targets'],[2])
                return json.dumps(dict(choices=[dict(message=dict(content=json.dumps(dict(lines=[dict(id=2,subtitle='Gì vậy?',dub='Gì vậy?',short='Sao?')]))))]))
            e.translate(p,mock)
            self.assertEqual(p['rows'][0]['dub'],'Chờ anh chút.')
            self.assertEqual(p['rows'][1]['dub'],'Gì vậy?')
    def test_invalid(self):
        with self.assertRaises(ValueError):e.parse('1\n00:00:03,001 --> 00:00:02,100\nX')
        with self.assertRaises(ValueError):e.trim(array('h',[0]*24000))
if __name__=='__main__':unittest.main()
