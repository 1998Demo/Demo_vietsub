import queue,threading,unittest,subprocess
from unittest.mock import patch
import startup as s

class Drawing:
    def __init__(self):
        self.items=[]
    def __getattr__(self,name):
        if not name.startswith('create_'):raise AttributeError(name)
        def add(*coords,**kw):
            self.items.append([name[7:],coords,kw])
            return len(self.items)-1
        return add
    def coords(self,i,*xy):self.items[i][1]=xy
    def itemconfigure(self,i,**kw):self.items[i][2].update(kw)

class Startup(unittest.TestCase):
    def test_motion(self):
        for fps in (15,30,60,120):
            p=0.
            for i in range(fps):
                new=s.ease(p,.68,1/fps)
                self.assertTrue(p<=new<=.68)
                p=new
            self.assertAlmostEqual(p,.68)
    def test_constant_items(self):
        c=Drawing()
        art=s.Artwork(c)
        n=len(c.items)
        for i in range(500):art.update(i/60,i/500,1,'Kiểm tra','Tại máy')
        self.assertEqual(n,len(c.items))
    def test_missing(self):
        q=queue.Queue()
        with patch('shutil.which',return_value=None):
            s.prepare(q,threading.Event())
        self.assertEqual(q.queue[-1][0],'limited')
        self.assertEqual(len(q.queue[-1][1]),2)
    def test_timeout(self):
        with patch('shutil.which',return_value='/ffmpeg'),patch('subprocess.run',side_effect=subprocess.TimeoutExpired('ffmpeg',6)):
            with self.assertRaises(RuntimeError):s.probe('ffmpeg')
    def test_real(self):
        q=queue.Queue()
        s.prepare(q,threading.Event())
        self.assertEqual(q.queue[-1],('build',))
    def test_cancel(self):
        q=queue.Queue()
        token=threading.Event()
        token.set()
        s.prepare(q,token)
        self.assertTrue(q.empty())
    def test_slow(self):
        q=queue.Queue()
        stop=threading.Event()
        release=threading.Event()
        entered=threading.Event()
        def wait(name):
            entered.set()
            release.wait(3)
            return name
        with patch('startup.probe',wait):
            t=threading.Thread(target=s.prepare,args=(q,stop))
            t.start()
            self.assertTrue(entered.wait(2))
            c=Drawing()
            art=s.Artwork(c)
            for i in range(60):art.update(i/60,.3,1,'Kiểm tra','Chờ')
            self.assertTrue(t.is_alive())
            release.set()
            t.join(2)
            self.assertEqual(q.queue[-1],('build',))
