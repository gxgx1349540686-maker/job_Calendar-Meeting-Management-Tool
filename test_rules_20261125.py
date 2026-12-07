import unittest,sqlite3
from datetime import datetime
from meeting_policy import TZ,target_week,classify
from meeting_fields import normalize
class Rules(unittest.TestCase):
 def test_cycle_boundaries(self):
  for stamp,expected in [('2026-11-26T08:59','2026-11-23'),('2026-11-26T09:00','2026-11-30'),('2026-12-03T08:59','2026-11-30')]:
   self.assertEqual(target_week({},datetime.fromisoformat(stamp).replace(tzinfo=TZ)),expected)
 def test_cutoff(self):
  db=sqlite3.connect(':memory:')
  self.assertEqual(classify(db,{},datetime(2026,11,27,20,59,tzinfo=TZ))[1],'常规提报')
  self.assertEqual(classify(db,{},datetime(2026,11,27,21,0,tzinfo=TZ))[1],'迟报待最高管理员核对')
  db.close()
 def test_duration(self):
  self.assertEqual(normalize({'名称':'业务决策会','议题':['a']*4},'2026-11-30')['时长分钟'],80)
  self.assertEqual(normalize({'名称':'业务决策会','议题':['a'],'时长分钟':40},'2026-11-30')['时长分钟'],40)
