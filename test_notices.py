import unittest
from unittest.mock import patch, MagicMock
import notices as n

class Notifications(unittest.TestCase):
 def test_repeat(self):
    box=n.Inbox()
    with patch('notices.time.time',side_effect=[1,10,41]):
        self.assertTrue(box.add('Lỗi','X','Y'))
        box.acknowledge()
        self.assertEqual(box.unread(),0)
        self.assertFalse(box.add('Lỗi','X','Y'))
        self.assertEqual(box.unread(),1)
        self.assertEqual(box.events[0]['count'],2)
        self.assertTrue(box.add('Lỗi','X','Y'))
        self.assertEqual(box.unread(),2)
 def test_limit(self):
    box=n.Inbox()
    for i in range(150):box.add('Xong',str(i),'ok')
    self.assertEqual(box.unread(),100)
 def test_privacy(self):
    for s in ['429','401','ffmpeg','Ollama','attributeerror','']:
        self.assertNotIn('SECRET',n.explain(s+'?key=SECRET'))
 def test_scan(self):
    with patch('notices.qwen.request',return_value={'models':[{'name':'qwen3:4b'}]}),patch('notices.shutil.which',return_value=None):
        rows=dict((a,c) for a,b,c in n.checks('qwen3:8b',False))
        self.assertEqual(rows['Qwen3'],'translate')
        self.assertIn('ffplay',rows)
        self.assertEqual(rows['AI đám mây'],'api')
        rows=[a for a,b,c in n.checks('qwen3:4b',True)]
        self.assertNotIn('Qwen3',rows)
        self.assertNotIn('AI đám mây',rows)
 def test_disconnected(self):
    with patch('notices.qwen.request',side_effect=RuntimeError()):
        self.assertIn('Ollama',[a for a,b,c in n.checks('qwen3:8b',False)])
 def test_sound(self):
    b=n.Bell.__new__(n.Bell)
    b.ui=MagicMock();b.paint=MagicMock();b.inbox=n.Inbox()
    b.opts={'Báo hoàn tất':False,'Âm báo lỗi':True}
    b.post('Xong','Test','x')
    self.assertEqual(b.inbox.unread(),0)
    for i in range(5):b.post('Lỗi','Test','x')
    b.ui.r.bell.assert_called_once()
