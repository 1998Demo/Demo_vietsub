import unittest
from timeline import layout
from copy import deepcopy
class CompactTracks(unittest.TestCase):
 def test_default(self):
    self.assertEqual(layout({'clips':[]}),['S2','V1','A1'])
 def test_source_only(self):
    self.assertEqual(layout({'clips':[{'k':'S1'},{'k':'A2'}]}),['S1','V1','A2'])
 def test_switch(self):
    m={'clips':[{'k':k} for k in ('V1','S1','S2','A1','A2','C1','V2','F1')],'locked':['A2'],'hidden':['S1']}
    before=deepcopy(m)
    self.assertEqual(layout(m),['S2','V1','A1'])
    self.assertEqual(layout(m,selected='S1'),['S1','V1','A1'])
    self.assertEqual(layout(m,selected='A2'),['S2','V1','A2'])
    self.assertEqual(len(layout(m,False)),8)
    self.assertEqual(m,before)
