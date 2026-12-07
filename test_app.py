import unittest,tempfile
from pathlib import Path
from datetime import datetime
from app import Store,eligible,TZ
class Tests(unittest.TestCase):
 def test_storage(self):
  with tempfile.TemporaryDirectory() as d:
   path=Path(d)/'test.db';s=Store(path)
   self.assertEqual(len(s.rows()),1)
   s.db.execute("UPDATE tasks SET progress='已收20000元' WHERE id='T001'");s.db.commit();s.db.close()
   s=Store(path);self.assertEqual(s.rows()[0]['progress'],'已收20000元');s.db.close()
 def test_schedule(self):
  t={'userid':'u','status':'进行中','due':'2026-11-10'}
  self.assertTrue(eligible(t,datetime(2026,11,10,10,tzinfo=TZ)))
  self.assertFalse(eligible(t,datetime(2026,11,10,9,tzinfo=TZ)))
  self.assertFalse(eligible(t,datetime(2026,11,8,10,tzinfo=TZ)))
  t['status']='已完成（负责人反馈）'
  self.assertFalse(eligible(t,datetime(2026,11,10,10,tzinfo=TZ)))
if __name__=='__main__':unittest.main()
