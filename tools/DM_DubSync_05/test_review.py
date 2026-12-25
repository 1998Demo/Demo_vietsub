import json, tempfile, unittest
from pathlib import Path
from test_engine import fixture
import engine as e
import review

class ReviewTests(unittest.TestCase):
    def test_video(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)
            project=fixture(p)
            project['rows'][0]['manual']=True
            path=p/'test.mp4'
            e.ff(['-f','lavfi','-i','testsrc2=s=160x90:d=4','-c:v','mpeg4',str(path)])
            def mock(route,body):
                parts=body['messages'][1]['content']
                if isinstance(parts,str):
                    ids=[2]
                else:
                    self.assertEqual(len(parts),5)
                    self.assertIn('data:image/jpeg;base64,',parts[2]['image_url']['url'])
                    ids=[1,2]
                lines=[dict(id=i,subtitle='S',dub='D',short='D',first=3,last=10,visible=i==2) for i in ids]
                return json.dumps(dict(choices=[dict(message=dict(content=json.dumps(dict(lines=lines))))]))
            review.detailed(project,path,request=mock)
            a,b=project['rows']
            self.assertEqual(a['dub'],'Chờ anh chút.')
            self.assertNotIn('visual',a)
            self.assertEqual(e.window(b),(2200,3000))
            out=e.render(project,p)
            self.assertIn('Chờ anh chút.',(out/'Review.html').read_text(encoding='utf-8'))
    def test_guard(self):
        row=dict(start=400,end=1400,mouth_start=420)
        grid=dict(begin=200,count=14,step=100)
        obj=dict(visible=True,first=3,last=10)
        review.hints(row,obj,grid)
        self.assertEqual(e.window(row),(420,1400))
        del row['mouth_start']
        for result in [dict(obj,visible=False),dict(obj,last=22),dict(obj,first=0),dict(obj,last=5)]:
            review.hints(row,result,grid)
            self.assertNotIn('visual',row)
        review.hints(row,obj,dict(grid,step=250))
        self.assertNotIn('visual',row)
    def test_atomic(self):
        with tempfile.TemporaryDirectory() as d:
            project=fixture(Path(d))
            before=json.dumps(project)
            def mock(route,body):
                parts=body['messages'][1]['content']
                lines=[dict(id=i,subtitle='S',dub='D',short='D') for i in ([1,2] if isinstance(parts,str) else [2])]
                return json.dumps(dict(choices=[dict(message=dict(content=json.dumps(dict(lines=lines))))]))
            with self.assertRaises(ValueError):review.detailed(project,request=mock)
            self.assertEqual(json.dumps(project),before)

    def test_measured_rewrite(self):
        from unittest.mock import patch
        from array import array
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)
            project=fixture(p)
            project['rows']=project['rows'][:1]
            project['rows'][0]['review']={'note':'Test'}
            def voice(project,row,text,folder,online):
                return array('h',[2000]*(24000 if text=='Đợi anh.' else 42000))
            with patch('engine.speech',voice),patch('review.rewrite',return_value='Đợi anh.') as mock:
                out=e.render(project,p,True)
                self.assertEqual(mock.call_count,1)
                self.assertEqual(json.loads((out/'A1.json').read_text(encoding='utf-8'))[0]['text'],'Đợi anh.')
                project['rows'][0]['manual']=True
                e.render(project,p,True)
                self.assertEqual(mock.call_count,1)
