import unittest, threading, json, queue
from unittest.mock import patch, MagicMock
from contextlib import ExitStack
from copy import deepcopy
import qwen_local as Q
from studio_core import clip, subtitles
import studio


class QwenTests(unittest.TestCase):
    def setUp(self):
        self.m = dict(file='demo',locked=[],hidden=['S1'],clips=[
            clip('S1',i*2000,i*2000+2000,'你好',pair=str(i)) for i in range(48)])
        self.calls = []
        self.stop = threading.Event()
        mock=patch.object(Q,'request',side_effect=self.server)
        mock.start()
        self.addCleanup(mock.stop)

    def server(self,path,body=None):
        if path=='/api/tags':
            return {'models':[{'name':x} for x in Q.MODELS.values()]}
        self.assertEqual(path,'/api/chat')
        self.assertFalse(body['think'])
        self.assertEqual(body['options']['temperature'],.2)
        data=json.loads(body['messages'][1]['content'])
        self.calls.append(data)
        items=[dict(id=i,text=f'Chào {i}',speaker='Lan') for i in reversed(data['targets'])
               if i!=4 or len(self.calls)>1]
        return {'message':{'content':json.dumps({'items':items})}}

    def translate(self):
        return Q.translate(self.m,'qwen3:4b','',self.stop,lambda *args:None)

    def test_full_track_dialog(self):
        done = self.translate()
        new_clips, warnings = Q.prepare(self.m, done)
        self.assertEqual([len(c['targets']) for c in self.calls], [15, 1, 15, 15, 3])
        self.assertEqual(self.calls[1]['targets'], [4])
        self.assertEqual([c['id'] for c in self.calls[2]['context']], list(range(11, 36)))
        self.assertIn('Lan', self.calls[2]['characters'])
        s2_texts = [x['text'] for x in sorted([c for c in new_clips if c['k'] == 'S2'], key=lambda c: c['a'])]
        self.assertEqual(s2_texts, [f'Chào {i}' for i in range(1, 49)])
        self.assertEqual(warnings, [])

    def test_corrupt(self):
        for text in ['','你好','{"items":[]}', '<think>reason</think>','pending']:
            self.assertFalse(Q.parse({'message':{'content':json.dumps({'items':[dict(id=1,text=text)]})}},[1]))
        self.assertFalse(Q.parse({'message':{'content':'invalid'}},[1]))

    def test_no_partial(self):
        before=deepcopy(self.m)
        with patch.object(Q,'parse',return_value={}):
            with self.assertRaises(ValueError):self.translate()
        self.assertEqual(self.m,before)

    def test_old_style_audio(self):
        old=clip('S2',0,1300,'Cũ',pair='0')
        self.m['clips'] += [old,clip('A1',0,1300,pair='0')]
        clips,warning=Q.prepare(self.m,self.translate())
        self.assertEqual(clips[0]['id'],old['id'])
        self.assertEqual(clips[0]['b'],1300)
        self.assertTrue(clips[-1]['obsolete'])
        self.assertEqual(old['text'],'Cũ')

    def test_cancel(self):
        self.stop.set()
        with self.assertRaises(RuntimeError):self.translate()
        self.assertEqual(self.calls,[])

    def test_model(self):
        with self.assertRaises(ValueError):Q.check('remote')
        with patch.object(Q,'request',return_value={'models':[]}):
            with self.assertRaises(RuntimeError):self.translate()

    def test_cps(self):
        self.m['clips'][0]['b']=100
        clips,warnings=Q.prepare(self.m,self.translate())
        self.assertEqual(warnings,[1])
        self.assertEqual(clips[0]['text'],'Chào 1')
