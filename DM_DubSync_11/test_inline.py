import unittest,json,tkinter as tk
from pathlib import Path
from unittest.mock import Mock
import inline_s2 as ui,lettering as lt

class DirectS2(unittest.TestCase):
    def setUp(self):
        self.project=json.loads(Path(__file__).with_name('S01E485').joinpath('session.json').read_text(encoding='utf8'))
        self.row=self.project['rows'][1]
    def test_trace(self):
        interp=tk.Tcl()
        b=object.__new__(ui.Bar)
        b.context=lambda:(self.project,1,None,'Thử')
        b.v={'enabled':tk.BooleanVar(interp,False),'size':tk.StringVar(interp,'38')}
        b.syncing=False
        b.request=Mock()
        b.repaint=Mock()
        b.note=tk.StringVar(interp)
        for k,v in b.v.items():v.trace_add('write',lambda *a,key=k:b.changed(key))
        b.v['size'].set('58')
        self.assertEqual(lt.resolve(self.project,'subtitle')['size'],58)
        self.assertTrue(b.v['enabled'].get())
        b.v['size'].set('')
        self.assertEqual(lt.resolve(self.project,'subtitle')['size'],58)
        b.v['enabled'].set(False)
        self.assertFalse(lt.resolve(self.project,'subtitle')['enabled'])
    def test_independent(self):
        old=(self.row['source'],self.row['dub'])
        self.assertTrue(ui.edit(self.row,'Làm gì thế?'))
        self.assertEqual(old,(self.row['source'],self.row['dub']))
        self.assertTrue(self.row['manual'])
    def test_live(self):
        ui.change(self.project,'font','DejaVu Serif')
        ui.change(self.project,'size',42)
        p,ms=ui.frame(self.project,1,'Đợi tôi với!')
        self.assertEqual(len(p['rows']),1)
        self.assertEqual(p['rows'][0]['id'],2)
        image=lt.preview(p,None,ms,(304,186))
        ui.change(self.project,'color','#FFFF00')
        ui.change(self.project,'size',67)
        p2,ms2=ui.frame(self.project,1,'Đợi tôi với!')
        self.assertNotEqual(image,lt.preview(p2,None,ms2,(304,186)))
        self.assertEqual(lt.resolve(p,'subtitle')['size'],42)
        next_frame,_=ui.frame(json.loads(json.dumps(self.project)),2,'Câu sau.')
        self.assertEqual(lt.resolve(next_frame,'subtitle')['size'],67)
