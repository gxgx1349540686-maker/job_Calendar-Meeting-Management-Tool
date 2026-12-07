import unittest,json,sqlite3,asyncio
from datetime import date
from types import SimpleNamespace as N
from unittest.mock import patch,AsyncMock
from operations_progress import weekly_progress,match_candidates
import operations_automation as a
class OperationsTests(unittest.TestCase):
 def test_week_boundaries_and_merge(self):
  w=weekly_progress([('11月23日进展','甲'),('11月29日进展','乙'),('11月30日进展','丙')],date(2026,11,27))
  self.assertEqual(w['2026-11-23'],'甲；乙');self.assertEqual(w['2026-11-30'],'丙')
 def test_mutable_owner_and_deadline(self):
  old={'事项内容':'优化服务流程','端口':'运营','事项类型':'专项','责任人':'甲','_weeks':{'2026-11-02':'历史进展内容'}}
  new=dict(old,责任人='乙',截止日期='2026-12-01')
  self.assertEqual(match_candidates(new,{'stable':old}),['stable'])
 def test_report_all_and_progress(self):
  db=sqlite3.connect(':memory:');a.initialize(db)
  baseline={}
  for i in range(8):
   row={'事项内容':'事项'+str(i),'责任人':'甲','截止日期':'2026-11-20','状态':'待跟进','_weeks':{'2026-11-23':'已推进' if i==0 else '未填报'}}
   baseline[str(i)]=dict(row,_weeks={'2026-11-23':'未填报'})
   db.execute('INSERT INTO operations_items VALUES(?,?,?)',(str(i),json.dumps(row),'2026-11-27'))
  db.execute('INSERT INTO operations_observations VALUES(?,?)',('2026-11-23',json.dumps(baseline)))
  result=a.digest(db,date(2026,11,27));self.assertIn('共 8 条未完成，其中有进展 1 条，延期8条',result);self.assertIn('1、事项0',result);self.assertIn('3、事项2',result);self.assertNotIn('4、',result)
 def test_unknown_delivery_no_retry(self):
  db=sqlite3.connect(':memory:');a.initialize(db);bot=N(send_message=AsyncMock(side_effect=RuntimeError('unknown')))
  with self.assertRaises(RuntimeError):asyncio.run(a.deliver(db,bot,'slot','recipient','文字'))
  with self.assertRaises(ValueError):asyncio.run(a.deliver(db,bot,'slot','recipient','文字'))
  self.assertEqual(bot.send_message.await_count,1)
 def test_chunks_preserve_all(self):
  text='事项内容'*4000;parts=a.chunks(text);self.assertEqual(''.join(parts),text);self.assertTrue(all(len(p.encode())<=2500 for p in parts))
if __name__=='__main__':unittest.main()
