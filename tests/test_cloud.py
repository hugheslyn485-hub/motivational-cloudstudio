import pathlib,unittest,importlib.util,sys
ROOT=pathlib.Path(__file__).resolve().parents[1]
spec=importlib.util.spec_from_file_location('cloud_studio',ROOT/'make_video.py')
mod=importlib.util.module_from_spec(spec)
sys.modules['cloud_studio']=mod
spec.loader.exec_module(mod)
class CloudTests(unittest.TestCase):
 def test_word_timing_chunks(self):
  words=[{'word':v,'start':i*.4,'end':(i+1)*.4} for i,v in enumerate(['Today','is','your','chance','to','act'])]
  out=mod.transcript_chunks(words,max_words=4,max_seconds=1.9)
  self.assertEqual(len(out),2)
  self.assertEqual(out[0].text,'Today is your chance')
  self.assertAlmostEqual(out[1].start,1.6)
 def test_anchor_from_fallback_cues(self):
  cues=[mod.Caption(7,9,'You can do hard things')]
  self.assertTrue(mod.anchor_present(cues,{'in':7,'out':9,'anchor':'do hard things'}))
  self.assertFalse(mod.anchor_present(cues,{'in':7,'out':9,'anchor':'not the same'}))
 def test_integrated_workflow_present(self):
  y=(ROOT/'.github/workflows/render.yml').read_text()
  self.assertIn('workflow_dispatch:',y)
  self.assertIn('actions/upload-artifact@v4',y)
  self.assertIn('gh release create',y)
  self.assertIn('python make_video.py',y)
  self.assertIn('push:',y)
if __name__=='__main__':unittest.main()

class ASRPipelineSmokeTests(unittest.TestCase):
 def test_transcript_extract_and_source_time_mapping(self):
  # A mock transcript tests the FFmpeg/audio slicing and timing contract.
  import subprocess, tempfile
  from types import SimpleNamespace
  with tempfile.TemporaryDirectory() as t:
   fixture=pathlib.Path(t)/'fixture.mp4'
   subprocess.run(['ffmpeg','-nostdin','-y','-v','error',
       '-f','lavfi','-i','color=c=black:s=160x120:r=10',
       '-f','lavfi','-i','sine=frequency=450:sample_rate=16000',
       '-t','3','-c:v','libx264','-c:a','aac',str(fixture)],check=True)
   class Model:
    def transcribe(self,wav,**kwargs):
     self_segs=[SimpleNamespace(words=[SimpleNamespace(start=.25,end=.65,word='Work'),SimpleNamespace(start=.7,end=1.15,word='hard')],text='Work hard')]
     return iter(self_segs),None
   old=mod.CACHE
   try:
    mod.CACHE=pathlib.Path(t)/'cache'
    captions=mod.transcribe_missing('demo',fixture,[{'in':.4,'out':2.4}],Model())
    self.assertTrue(captions)
    self.assertAlmostEqual(captions[0].start,.65)
    self.assertEqual(captions[0].text,'Work hard')
   finally: mod.CACHE=old
