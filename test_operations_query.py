import asyncio,json,sqlite3,unittest
from datetime import date,datetime
from types import SimpleNamespace as N
from unittest.mock import AsyncMock,patch
import operations_automation as ops
import operations_query as query
from meeting_policy import TZ

class QueryTests(unittest.TestCase):
 def fixture(self):
  db=sqlite3.connect(':memory:');self.addCleanup(db.close);ops.initialize(db)
  row={'事项内容':'服务优化','责任人':'甲','状态':'否','端口':'运营','截止日期':'2026-10-01','_weeks':{'2026-11-30':'已推进','2026-11-23':'旧周进展'}}
  db.execute('INSERT INTO operations_items VALUES(?,?,?)',('A',json.dumps(row),'2026-12-01'));db.commit();w=N(db=db,extract=AsyncMock());bot=N(send_message=AsyncMock(return_value={'errcode':0}));return w,bot
 def handle(self,w,b,mid='q',text='查看中台事项进展',actor='admin'):
  with patch.object(ops,'ADMIN','admin'),patch.object(ops,'KNOWN_NAMES',{'leader':'审批人乙'}),patch('special_inquiries.contacts',return_value={'甲':'owner'}),patch.object(query,'today',return_value=date(2026,12,1)):
   return asyncio.run(ops.handle(w,b,actor,mid,text))
 def test_admin_query_refresh_once_and_return_one_report(self):
  w,b=self.fixture();w.extract.return_value={'相关':True,'查看进展':True,'动作':[]}
  with patch.object(ops,'synchronize',new=AsyncMock(return_value=1)) as refresh:
   answer=self.handle(w,b);again=self.handle(w,b);self.assertEqual(refresh.await_count,1);self.assertEqual(w.extract.await_count,1);self.assertEqual(answer,again)
  self.assertTrue(answer.startswith('【中台事项跟进｜2026-12-01】'));b.send_message.assert_not_awaited();self.assertEqual(w.db.execute('SELECT state FROM operations_manual_reports').fetchone()[0],'已生成')
 def test_actual_reply_receipt_records_context_only_once(self):
  w,b=self.fixture();w.extract.return_value={'查看进展':True,'动作':[]}
  with patch.object(ops,'synchronize',new=AsyncMock(return_value=1)):answer=self.handle(w,b)
  self.assertEqual(w.db.execute("SELECT count(*) FROM operations_conversations WHERE role='机器人'").fetchone()[0],0)
  self.assertTrue(query.record_delivery(w.db,'admin','q',answer));self.assertFalse(query.record_delivery(w.db,'admin','q',answer));self.assertEqual(w.db.execute('SELECT state FROM operations_manual_reports').fetchone()[0],'已回复')
  with patch.object(ops,'synchronize',new=AsyncMock()) as refresh:again=self.handle(w,b);refresh.assert_not_awaited()
  self.assertIn('已回复',again);self.assertNotIn('【中台事项跟进',again)
 def test_receipt_for_different_content_not_marked_delivered(self):
  w,b=self.fixture();w.extract.return_value={'查看进展':True,'动作':[]}
  with patch.object(ops,'synchronize',new=AsyncMock(return_value=1)):self.handle(w,b)
  self.assertFalse(query.record_delivery(w.db,'admin','q','别的回复'));self.assertEqual(w.db.execute('SELECT state FROM operations_manual_reports').fetchone()[0],'已生成')
 def test_query_does_not_consume_automatic_report_slot(self):
  w,b=self.fixture();w.extract.return_value={'查看进展':True,'动作':[]}
  with patch.object(ops,'synchronize',new=AsyncMock(return_value=1)):self.handle(w,b)
  self.assertEqual(w.db.execute('SELECT count(*) FROM operations_report_messages').fetchone()[0],0)
 def test_query_plus_instruction_keeps_both(self):
  w,b=self.fixture();w.extract.return_value={'查看进展':True,'动作':[{'类型':'催办','事项编号':'A','转述':'补齐进展'}]}
  with patch.object(ops,'synchronize',new=AsyncMock(return_value=1)):answer=self.handle(w,b,text='查看中台事项进展，同时催办服务优化')
  self.assertIn('【中台事项跟进',answer);self.assertIn('已发送',answer);self.assertEqual(b.send_message.await_count,1);self.assertEqual(b.send_message.call_args.args[0],'owner')
 def test_failed_refresh_does_not_return_old_data_as_current(self):
  w,b=self.fixture();w.extract.return_value={'查看进展':True,'动作':[]}
  with patch.object(ops,'synchronize',new=AsyncMock(side_effect=RuntimeError('injected'))) as refresh:
   answer=self.handle(w,b);self.handle(w,b);self.assertEqual(refresh.await_count,1)
  self.assertNotIn('【中台事项跟进',answer);self.assertIn('获取未完成',answer)
 def test_default_query_is_current_week_even_on_monday(self):
  self.assertEqual(query.report_week('本周',date(2026,12,7)),date(2026,12,7));self.assertEqual(query.report_week('上周',date(2026,12,7)),date(2026,11,30))
 def test_explicit_previous_week(self):
  w,b=self.fixture();w.extract.return_value={'查看进展':True,'统计周':'上周','动作':[]}
  with patch.object(ops,'synchronize',new=AsyncMock(return_value=1)):answer=self.handle(w,b)
  self.assertIn('2026-11-23至2026-11-29',answer)
 def test_negative_query_veto(self):
  w,b=self.fixture();w.extract.return_value={'查看进展':True,'查询原文':'不要查看中台事项进展','动作':[]}
  with patch.object(ops,'synchronize',new=AsyncMock()) as refresh:self.handle(w,b,text='不要查看中台事项进展');refresh.assert_not_awaited()
 def test_unauthorized_actor_cannot_trigger_manual_refresh(self):
  w,b=self.fixture();w.extract.return_value={'查看进展':True,'动作':[]}
  with patch.object(ops,'synchronize',new=AsyncMock()) as refresh:self.assertIsNone(self.handle(w,b,actor='stranger'));refresh.assert_not_awaited();w.extract.assert_not_awaited()
 def test_department_leader_existing_query_can_fall_back(self):
  w,b=self.fixture();w.extract.return_value={'查看进展':True,'动作':[]}
  with patch.object(ops,'synchronize',new=AsyncMock()) as refresh:self.assertIsNone(self.handle(w,b,actor='leader'));refresh.assert_not_awaited()
 def test_query_message_content_conflict_safe(self):
  w,b=self.fixture();w.extract.return_value={'查看进展':True,'动作':[]}
  with patch.object(ops,'synchronize',new=AsyncMock(return_value=1)) as refresh:self.handle(w,b);answer=self.handle(w,b,text='查看上周事项进展');self.assertEqual(refresh.await_count,1)
  self.assertIn('不一致',answer)
 def test_thursday_and_monday_schedules_no_friday(self):
  self.assertIsNone(ops.report_slot(datetime(2026,12,3,13,59,tzinfo=TZ)))
  self.assertEqual(ops.report_slot(datetime(2026,12,3,14,tzinfo=TZ)),('2026-12-03:thu14',date(2026,11,30)))
  self.assertIsNone(ops.report_slot(datetime(2026,12,4,14,tzinfo=TZ)))
  self.assertEqual(ops.report_slot(datetime(2026,12,7,10,tzinfo=TZ)),('2026-12-07:mon10',date(2026,11,30)))

 def test_no_followup_but_positive_query_is_not_global_veto(self):
  w,b=self.fixture();w.extract.return_value={'查看进展':True,'动作':[]}
  with patch.object(ops,'synchronize',new=AsyncMock(return_value=1)) as refresh:answer=self.handle(w,b,text='不要催办，先查看中台事项进展');self.assertEqual(refresh.await_count,1)
  self.assertIn('【中台事项跟进',answer);b.send_message.assert_not_awaited()

if __name__=='__main__':unittest.main()
