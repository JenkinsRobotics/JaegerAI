import unittest
from focus import path_to, speakable

class FocusTest(unittest.TestCase):
    def test_camera_axes(self):
        from focus import to_device,from_device
        self.assertEqual(to_device(32,-6),(-6,32))
        self.assertEqual(from_device(-21600,115200),(32,-6))
    def test_motion(self):
        pts=path_to(-85,85)
        self.assertEqual(pts[-1],85)
        self.assertTrue(all(abs(b-a)<=12 for a,b in zip([-85]+pts,pts)))
        with self.assertRaises(ValueError): path_to(0,170)
    def test_reaction(self):
        self.assertFalse(speakable('NONE',True,300))
        self.assertFalse(speakable('Nice escape!',False,300))
        self.assertFalse(speakable('Nice escape!',True,15))
        self.assertTrue(speakable('Nice escape!',True,300))
if __name__=='__main__':unittest.main()
