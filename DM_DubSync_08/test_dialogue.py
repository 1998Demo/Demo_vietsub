import json,unittest
from unittest.mock import patch
import engine as e
import dialogue as d

def line(i,text):
    return dict(id=i,subtitle=text,dub=text)
def response(lines):
    return json.dumps(dict(choices=[dict(message=dict(content=json.dumps(dict(lines=lines))))]))
class Dialogue(unittest.TestCase):
    def setUp(self):
        self.p=e.parse('1\n00:00:00,000 --> 00:00:02,000\nNV1: 懒得理你\n\n2\n00:00:05,000 --> 00:00:06,000\n走吧')
    def test_retry(self):
        for bad in [[],[line(2,'走吧')],[line(2,'Đi.'),line(2,'Về.')],[line(2,'')]]:
            calls=[]
            def req(route,body):
                calls.append(json.loads(body['messages'][1]['content'])['targets'])
                return response([line(2,'Đi thôi.')] if len(calls)==2 else bad+[line(1,'Chẳng buồn nói chuyện với cậu.')])
            self.assertEqual(e.translate(self.p,req),[])
            self.assertEqual(calls,[[1,2],[2]])
            self.assertEqual(self.p['rows'][0]['subtitle'],'Chẳng buồn nói chuyện với cậu.')
    def test_missing_forever(self):
        calls=[]
        def req(*a):
            calls.append(1)
            return response([line(2,'Đi thôi.')])
        self.assertEqual(e.translate(self.p,req),[1])
        self.assertEqual(len(calls),3)
        self.assertEqual(self.p['rows'][1]['dub'],'Đi thôi.')
    def test_manual_gap(self):
        r=self.p['rows'][0]
        r.update(manual=True,subtitle='Chẳng buồn chấp cậu nữa.')
        self.assertTrue(any('sắc thái' in n for n in d.warnings(r)))
        e.translate(self.p,lambda *a:response([line(2,'Đi thôi.'),line(1,'Chẳng buồn nói chuyện với cậu.')]),repair=True)
        self.assertEqual(r['subtitle'],'Chẳng buồn chấp cậu nữa.')
        self.assertEqual(r['dub'],'Chẳng buồn nói chuyện với cậu.')
        self.assertEqual(self.p['rows'][1]['dub'],'Đi thôi.')
    def test_gap(self):
        ref=e.parse('1\n00:00:02,100 --> 00:00:03,150\n嗯')['rows']
        self.assertEqual(len(d.compare(self.p['rows'],ref)),1)
        self.assertTrue(d.insert(self.p,ref[0]))
        self.assertFalse(d.insert(self.p,ref[0]))
        self.assertEqual([r['id'] for r in self.p['rows']],[1,3,2])
    def test_render_guard(self):
        self.p['rows'][0].update(dub='懒得理你',subtitle='Chào.')
        with self.assertRaisesRegex(ValueError,'Dịch bù'):e.render(self.p,'.')
    def test_no_requery(self):
        for r in self.p['rows']:r.update(dub='Xong.',subtitle='Xong.')
        with patch('engine.api') as fn:
            e.translate(self.p,fn,repair=True)
            fn.assert_not_called()
