import json,tempfile,unittest,sys
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import patch, Mock
import channels as c
class Channels(unittest.TestCase):
    def setUp(self):
        self.p=json.loads((Path(__file__).parent/'S01E485/session.json').read_text(encoding='utf8'))
    def test_routes(self):
        self.p['local_voices']={'kokoro':{'A':'hung_thinh'}}
        self.assertEqual(c.jobs_for(self.p,'kokoro')[3]['voice'],'hung_thinh')
        self.assertEqual(c.jobs_for(self.p,'vieneu')[3]['voice'],'Hải Đăng')
        self.assertEqual(self.p['voices']['A'],'onyx')
    def test_empty(self):
        self.p['rows'][5]['dub']=''
        for k in c.VOICES:
            with self.assertRaises(ValueError):c.jobs_for(self.p,k)
    def test_kokoro(self):
        model=Mock()
        model.synthesize.return_value=([0.2],'abc')
        sf=Mock()
        with patch.dict(sys.modules,{'kokoro_vietnamese':NS(KokoroVietnamese=Mock(return_value=model)),'soundfile':sf}):
            c.build('kokoro','diem_trinh')('A lô','a.wav')
            sf.write.assert_called_once_with('a.wav',[0.2],24000)
    def test_vieneu(self):
        model=Mock()
        with patch.dict(sys.modules,{'vieneu':NS(Vieneu=Mock(return_value=model))}):
            c.build('vieneu','Hải Đăng')('A lô','a.wav')
            model.infer.assert_called_once_with('A lô',voice='Hải Đăng')
    def test_no_fallback(self):
        with tempfile.TemporaryDirectory() as tmp,patch('channels.generate',side_effect=RuntimeError('offline')),patch('engine.api') as api:
            with self.assertRaises(RuntimeError):c.render(self.p,'piper',Path(tmp))
            api.assert_not_called()
