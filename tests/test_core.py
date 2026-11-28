import importlib.util
import json
import pathlib
import tempfile
import unittest

ROOT=pathlib.Path(__file__).resolve().parents[1]
spec=importlib.util.spec_from_file_location('studio', ROOT/'make_video.py')
mod=importlib.util.module_from_spec(spec)
import sys
sys.modules['studio']=mod
spec.loader.exec_module(mod)

class CoreTests(unittest.TestCase):
    def test_expected_runtime(self):
        x=json.loads((ROOT/'plan.json').read_text())
        total=sum(e['out']-e['in'] for e in x['clips'])
        self.assertAlmostEqual(total, 64.496, 3)
        self.assertEqual(len(x['sources']),5)
        self.assertEqual(len(set(x['sources'][e['source']]['speaker'] for e in x['clips'])),4)
    def test_transcode_link(self):
        got=mod.transcoded_video_url('https://upload.wikimedia.org/wikipedia/commons/a/ab/Demo.webm','Demo.webm',480)
        self.assertEqual(got,'https://upload.wikimedia.org/wikipedia/commons/transcoded/a/ab/Demo.webm/Demo.webm.480p.vp9.webm')
    def test_srt_parser(self):
        s='1\n00:00:01,000 --> 00:00:02,000\nHello world!\n\n2\n00:00:02,000 --> 00:00:03,100\nWe can win.\n'
        c=mod.srt_parse(s)
        self.assertEqual(len(c),2)
        self.assertAlmostEqual(c[-1].end,3.1)
        self.assertEqual(c[0].text,'Hello world!')
    def test_license_allowlist(self):
        mod.check_rights({'file':'x','license':'CC BY 3.0'},{'license_api':'CC BY 3.0'})
        mod.check_rights({'file':'x','license':'US public domain'},{'license_api':'Public domain'})
        with self.assertRaises(mod.StudioError):
            mod.check_rights({'file':'x','license':'CC BY 3.0'},{'license_api':'CC BY-NC 4.0'})
    def test_quote_fabrication_block(self):
        clip={'in':0,'out':2,'anchor':'hard work matters'}
        with self.assertRaises(mod.StudioError):
            mod.assert_anchor([mod.Caption(0,2,'Something else')],clip)
        mod.assert_anchor([mod.Caption(0,2,'Hard work matters')],clip)
    def test_caption_file(self):
        x={'sources':{'a':{'speaker':'REAL SPEAKER'}},'clips':[{'source':'a','in':2,'out':4}]}
        with tempfile.TemporaryDirectory() as t:
            f=mod.make_ass(x,{'a':[mod.Caption(2,4,'You can succeed')]},pathlib.Path(t),360,640)
            s=f.read_text()
            self.assertIn('REAL SPEAKER',s)
            self.assertIn('CAN',s)
            self.assertNotIn('STOCK WATERMARK',s)

if __name__=='__main__':unittest.main()
