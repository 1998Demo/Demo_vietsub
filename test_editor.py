import unittest,os,shutil,tempfile,time
from pathlib import Path
from unittest.mock import patch
from types import SimpleNamespace
import tkinter as tk
from studio import Studio,C,subtitles

@unittest.skipUnless((os.environ.get('DISPLAY') or os.name=='nt') and shutil.which('ffmpeg'),'GUI and FFmpeg required')
class Editor(unittest.TestCase):
 def test_workspace(self):
    r=tk.Tk();s=Studio(r);r.geometry('1366x768');r.update()
    errors=[]
    r.report_callback_exception=lambda t,v,b:errors.append(str(v))
    def until(fn):
        end=time.time()+15
        while not fn() and time.time()<end:r.update();time.sleep(.012)
        self.assertTrue(fn(),errors)
    try:
        with tempfile.TemporaryDirectory() as d:
            src=str(Path(d,'source.mp4'))
            C.L.run(C.base()+['-f','lavfi','-i','testsrc2=size=320x180:rate=24:duration=1','-f','lavfi','-i','sine=duration=1','-c:v','libx264','-c:a','aac',src])
            s.open(src);until(lambda:hasattr(s,'W'))
            s.grid_toggle();s.draw_blur()
            x=s.view.winfo_width()//2;y=s.view.winfo_height()//2
            s.canvas_down(SimpleNamespace(x=x-40,y=y-20));s.drop_box(SimpleNamespace(x=x+40,y=y+20))
            self.assertTrue(s.current()['blur'])
            s.add('S2');w=s.words;w.delete('1.0','end');w.insert('end','Tạm biệt!')
            until(lambda:s.current()['text']=='Tạm biệt!')
            s.mute();self.assertIn('A2',s.m['hidden']);s.mute()
            s.queue_view()
            with patch('studio.fd.asksaveasfilename',side_effect=[str(Path(d,f'{i}.mp4')) for i in range(2)]):
                s.enqueue();s.edit(s.current(),'text','Hẹn gặp lại');s.enqueue()
            self.assertEqual(subtitles(s.jobs[0][1],'S2')[0]['text'],'Tạm biệt!')
            s.next_job();until(lambda:not s.processing)
            self.assertEqual([j[2] for j in s.jobs],['Đã xuất']*2)
            self.assertFalse(errors)
    finally:s.close()
