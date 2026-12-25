import unittest
import tempfile
from pathlib import Path
import identity
from test_startup import Drawing
from startup import Artwork

class Branding(unittest.TestCase):
    def test_default(self):
        with tempfile.TemporaryDirectory() as d:
            base=Path(d)
            f=base/'identity.json'
            self.assertEqual(identity.read(base),identity.DEFAULT)
            f.write_text('invalid')
            self.assertEqual(identity.read(base),identity.DEFAULT)
            f.write_text('{"name":"Studio Lan","accent":"#00cccc","tagline":""}')
            cfg=identity.read(base)
            self.assertEqual(cfg['name'],'Studio Lan')
            self.assertEqual(cfg['accent'],'#00cccc')
            self.assertEqual(cfg['tagline'],identity.DEFAULT['tagline'])
    def test_bad_png(self):
        with tempfile.TemporaryDirectory() as d:
            f=Path(d)/'logo.png'
            f.write_bytes(b'not a PNG')
            self.assertIsNone(identity.png(None,f))
    def test_still(self):
        c=Drawing()
        a=Artwork(c)
        a.update(0,.5,1,'Test','',quiet=True)
        first=str(c.items[:a.label])
        a.update(1,.5,1,'Test','',quiet=True)
        self.assertEqual(first,str(c.items[:a.label]))
