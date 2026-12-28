import os,queue,shutil,subprocess,tempfile,time,unittest
from pathlib import Path
from unittest.mock import MagicMock,patch
import studio_core as C
import studio
WAV=str(Path(__file__).resolve().parent/'example'/'0001.wav')

@unittest.skipUnless(shutil.which('ffmpeg'),'needs ffmpeg')
class Playback(unittest.TestCase):
    def test_window_and_gap(self):
        m=dict(dur=6800,hidden=[],clips=[C.clip('A1',6200,6600,file=WAV)])
        with tempfile.TemporaryDirectory() as d:
            blocks=list(C.audio_blocks(m,d,100,studio.proc,lambda:True))
            self.assertEqual([len(b) for b in blocks],[176400,882000,123480])
            self.assertFalse(any(blocks[0]+blocks[1]))
            self.assertTrue(any(blocks[2]))
    def test_long_project(self):
        m=dict(dur=18000000,hidden=[],clips=[C.clip('A1',n,n+400,file=WAV) for n in range(0,1000000,1000)])
        with tempfile.TemporaryDirectory() as d:
            args=C.mix_command(m,d,500050,501050)
            self.assertEqual(args.count('-i'),2)
            self.assertIn('-ss',args)
    @unittest.skipUnless(shutil.which('ffplay'),'needs ffplay')
    def test_seek_with_dialogue(self):
        with tempfile.TemporaryDirectory() as d,patch.dict(os.environ,SDL_AUDIODRIVER='dummy'),patch.object(studio.icons,'icon',return_value=''):
            video=str(Path(d,'test.mp4'))
            C.L.run(C.base()+['-f','lavfi','-i','color=red:s=320x180:r=25:d=6',video])
            obj=studio.Studio.__new__(studio.Studio)
            obj.m=C.new(video)
            obj.m['clips'] += [C.clip('A1',n,n+100,file=WAV) for n in range(0,5400,150)]
            obj.q=queue.Queue()
            obj.view=MagicMock()
            obj.view.winfo_width.return_value=324
            obj.view.winfo_height.return_value=184
            obj.at=0;obj.epoch=1;obj.procs=[];obj.playing=True
            obj.form=obj.head=obj.playbtn=obj.r=MagicMock()
            obj.status=MagicMock()
            obj.paint=MagicMock()
            obj.end=MagicMock()
            obj.decode()
            time.sleep(.05)
            obj.seek(3700)
            self.assertTrue(obj.playing)
            obj.decode()
            time.sleep(.08)
            obj.toggle()
            self.assertFalse(obj.playing)
            sub=C.clip('S2',3600,4900,'Xin chào')
            obj.m['clips'].append(sub)
            obj.mark=obj.draw=MagicMock()
            obj.edit(sub,'text','Xin chào bạn')
            self.assertEqual(sub['text'],'Xin chào bạn')
            obj.toggle()
            self.assertTrue(obj.playing)
            obj.decode()
            limit=time.monotonic()+5
            while not obj.end.called and time.monotonic()<limit:
                try:obj.q.get(timeout=.1)()
                except queue.Empty:pass
            obj.end.assert_called_once_with(obj.epoch)
            self.assertGreater(obj.paint.call_count,10)
            self.assertEqual(obj.paint.call_args_list[0].args[-1],3700)
            obj.status.assert_not_called()
            obj.stop()
