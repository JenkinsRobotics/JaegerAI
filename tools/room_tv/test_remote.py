import unittest
from remote import permitted
class Access(unittest.TestCase):
    def test_identity(self):
        self.assertFalse(permitted('','owner','GET','/',None,None,'https://host'))
        self.assertFalse(permitted('other','owner','GET','/frame',None,None,'https://host'))
        self.assertTrue(permitted('owner','owner','GET','/frame',None,None,'https://host'))
        self.assertFalse(permitted('owner','owner','POST','/stop','https://other','1','https://host'))
        self.assertTrue(permitted('owner','owner','POST','/ask','https://host','1','https://host'))
        self.assertFalse(permitted('owner','owner','GET','/other',None,None,'https://host'))
if __name__=='__main__':unittest.main()
