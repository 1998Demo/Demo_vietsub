import unittest,tempfile,os,tkinter as tk
from unittest.mock import patch
from pathlib import Path
import themes
from studio import Studio
class Themes(unittest.TestCase):
 def test_preferences(self):
    self.assertEqual(len(themes.PRESETS),16)
    with tempfile.TemporaryDirectory() as d,patch('themes.location',return_value=Path(d,'settings.json')):
        for n in themes.PRESETS:
            themes.save(n,{'RED':'#995522'})
            self.assertEqual(themes.load(),(n,{'RED':'#995522'}))
        themes.location().write_text('broken')
        self.assertEqual(themes.load(),(themes.DEFAULT,{}))
 @unittest.skipUnless(os.environ.get('DISPLAY') or os.name=='nt','GUI')
 def test_switch(self):
    with tempfile.TemporaryDirectory() as d,patch('themes.location',return_value=Path(d,'settings.json')):
        r=tk.Tk()
        try:
            s=Studio(r);r.update();s.prompt.insert('1.0','Ghi chú')
            for name in themes.PRESETS:
                s.theme_change(name,{});r.update()
                self.assertEqual(s.right.cget('bg').upper(),themes.PRESETS[name]['PANEL'])
                self.assertEqual(s.prompt.get('1.0','end-1c'),'Ghi chú')
            s.themebutton.invoke();r.update()
            p=s.picker
            body=p.winfo_children()[0]
            grid=body.winfo_children()[1]
            grid.winfo_children()[6].event_generate('<Button-1>',x=1,y=1);r.update()
            self.assertEqual(s.theme_name,'Gruvbox Material')
            self.assertFalse(p.winfo_exists())
        finally:r.destroy()
