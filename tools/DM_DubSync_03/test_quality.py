from unittest import TestCase
from unittest.mock import patch
import quality as q
import engine as e
from pathlib import Path
from tempfile import TemporaryDirectory
from array import array
import json

class Quality(TestCase):
    def test_terms(self):
        p={'glossary':{'李明':'Lý Minh'}}
        r={'source':'李明来了','subtitle':'Lý Minh tới rồi.'}
        self.assertTrue(q.safe_change(p,r,r['subtitle'],'Lý Minh tới.'))
        self.assertFalse(q.safe_change(p,r,r['subtitle'],'Minh tới.'))
    def test_negation_number_and_speaker(self):
        old='Anh chưa trả em 50 triệu.'
        r={'source':'你还没还我50万','subtitle':old}
        for bad in ['Anh trả em 50 triệu.','Anh chưa trả em 5 triệu.',
                    'Anh chưa trả em 50 nghìn.','Anh chưa trả chị 50 triệu.']:
            self.assertFalse(q.safe_change({},r,old,bad))
    def test_lost_negation(self):
        r=dict(source='不要去',subtitle='Đi đi.',dub='Đi đi.')
        self.assertIn('Kiểm tra ý phủ định trong lời đọc',q.language_notes({},r))
    def test_protected(self):
        p=e.parse('1\n00:00:00,000 --> 00:00:01,000\n不要去')
        p['rows'][0].update(subtitle='Đừng đi.',dub='Đừng đi.',short='Đi.')
        p['voices']['A']='test'
        with TemporaryDirectory() as d, patch('engine.speech',return_value=array('h',[1000]*40000)) as fn:
            out=e.render(p,d,True)
            self.assertEqual(fn.call_count,1)
            self.assertIn('Đừng đi.',(out/'A1.json').read_text(encoding='utf-8'))
    def test_session(self):
        p=e.parse('1\n00:00:00,000 --> 00:00:01,000\n等一下')
        p['rows'][0].update(subtitle='Đợi một chút.',dub='Đợi một chút.',short='Đợi chút.')
        p['voices']['A']='test'
        with TemporaryDirectory() as d, patch('engine.speech',side_effect=[array('h',[1000]*40000),array('h',[1000]*24000)]):
            out=e.render(p,d,True)
            saved=json.loads((out/'session.json').read_text(encoding='utf-8'))['rows'][0]
            self.assertEqual(saved['dub'],'Đợi chút.')
            self.assertEqual(saved['original_dub'],'Đợi một chút.')
    def test_missing_voice(self):
        p=e.parse('1\n00:00:00,000 --> 00:00:01,000\n话')
        p['rows'][0].update(subtitle='Lời.',dub='Lời.')
        with TemporaryDirectory() as d,patch('engine.api') as fn:
            with self.assertRaises(ValueError):e.render(p,d,True)
            fn.assert_not_called()
