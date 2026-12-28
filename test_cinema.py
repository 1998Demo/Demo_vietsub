import unittest, shutil, wave, tempfile, sys
from pathlib import Path
from unittest.mock import patch, MagicMock
import channels as c

class Cinema(unittest.TestCase):
    @unittest.skipUnless(shutil.which('ffmpeg'),'requires ffmpeg')
    def test_effects(self):
        with tempfile.TemporaryDirectory() as d:
            dest=Path(d)/'test.wav'
            for preset in c.CINEMA:
                c.cinema_audio(c.ROOT/'example'/'0001.wav',dest,preset)
                with wave.open(str(dest),'rb') as w:
                    self.assertEqual(w.getframerate(),48000)
                    self.assertGreater(w.getnframes(),100)
                    self.assertTrue(any(w.readframes(w.getnframes())))
    @patch('channels.shutil.which',return_value='ffmpeg')
    def test_selection(self,_):
        sdk=MagicMock()
        model=sdk.Vieneu.return_value
        jobs=[dict(voice=k,id=i,text='Test') for i,k in enumerate(c.CINEMA)]
        with patch.dict(sys.modules,{'vieneu':sdk}), tempfile.TemporaryDirectory() as d, patch('channels.cinema_audio'):
            model.list_preset_voices.return_value=[]
            with self.assertRaises(ValueError):c.cinema_worker(jobs,Path(d))
            model.infer.assert_not_called()
            model.list_preset_voices.return_value=[(v[0],i) for i,v in enumerate(c.CINEMA.values())]
            c.cinema_worker(jobs,Path(d))
            self.assertEqual([a.kwargs['voice'] for a in model.infer.call_args_list],[v[0] for v in c.CINEMA.values()])
