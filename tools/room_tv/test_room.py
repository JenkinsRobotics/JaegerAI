import unittest
from room import allowed, recent

class RoomTest(unittest.TestCase):
    def test_guards(self):
        d=dict(ready=True,camera_awake=True,estop_latched=False,modules={k:{'enabled':True} for k in ('camera_gimbal','voice_duplex','watch_with_me','live_vision')})
        self.assertTrue(allowed(d))
        for change in [dict(estop_latched=True),dict(camera_awake=False),dict(modules={}),dict(ready=False)]:
            self.assertFalse(allowed(dict(d,**change)))
        self.assertFalse(allowed({}))
    def test_window(self):
        self.assertEqual(recent([(0,'old'),(91,'new')],100),[(91,'new')])

if __name__=='__main__': unittest.main()
