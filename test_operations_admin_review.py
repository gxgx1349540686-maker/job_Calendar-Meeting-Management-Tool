import asyncio,json,sqlite3,unittest,tempfile
from pathlib import Path
from datetime import datetime
from types import SimpleNamespace as N
from unittest.mock import patch,AsyncMock
import operations_automation as ops
from meeting_policy import TZ

class OperationsAdminReview(unittest.TestCase):
 def fixture(self):
  db=sqlite3.connect(':memory:');self.addCleanup(db.close);ops.initialize(db)
  row={'事项内容':'服务流程优化','责任人':'责任人甲','截止日期':'2026-12-10','状态':'进行中','_weeks':{'2026-11-30':'推进中'}}
  db.execute('INSERT INTO operations_items VALUES(?,?,?)',('item-a',json.dumps(row),'2026-12-04'));db.commit()
  tmp=tempfile.TemporaryDirectory(dir=Path(__file__).parent/'work');self.addCleanup(tmp.cleanup);root=Path(tmp.name);(root/'config.local.json').write_text('{}','utf-8')
  w=N(db=db,extract=AsyncMock(),ledgers={'运营':N(root=root)});bot=N(send_message=AsyncMock(return_value={'errcode':0}))
  return w,bot
 def tick(self,w,bot,current):
  with patch.object(ops,'KNOWN_NAMES',{'leader':'审批人乙'}),patch.object(ops,'ADMIN','admin'),patch.object(ops,'synchronize',new=AsyncMock(return_value=1)),patch('operations_rebuild.tick',new=AsyncMock()):asyncio.run(ops.tick(w,bot,current))
 def handle(self,w,bot,sender,mid,text):
  with patch.object(ops,'KNOWN_NAMES',{'leader':'审批人乙'}),patch.object(ops,'ADMIN','admin'),patch('special_inquiries.contacts',return_value={'责任人甲':'owner'}):return asyncio.run(ops.handle(w,bot,sender,mid,text))
 def test_friday_same_report_to_leader_and_admin(self):
  w,b=self.fixture();self.tick(w,b,datetime(2026,12,3,14,tzinfo=TZ));calls=b.send_message.call_args_list
  self.assertEqual([c.args[0] for c in calls],['leader','admin']);self.assertEqual(calls[0].args[1],calls[1].args[1]);self.assertIn('2026-11-30至2026-12-06',calls[0].args[1]['markdown']['content'])
 def test_monday_reports_previous_week_to_both(self):
  w,b=self.fixture();self.tick(w,b,datetime(2026,12,7,10,tzinfo=TZ));self.assertEqual(b.send_message.await_count,2)
  for c in b.send_message.call_args_list:self.assertIn('2026-11-30至2026-12-06',c.args[1]['markdown']['content']);self.assertIn('上周',c.args[1]['markdown']['content'])
 def test_repeat_tick_does_not_duplicate_either_recipient(self):
  w,b=self.fixture();t=datetime(2026,12,3,14,tzinfo=TZ);self.tick(w,b,t);self.tick(w,b,t);self.assertEqual(b.send_message.await_count,2)
 def test_existing_leader_receipt_only_adds_admin(self):
  w,b=self.fixture();w.db.execute('INSERT INTO operations_jobs VALUES(?,?,?)',('digest:2026-12-03:thu14:0','已发送',''));w.db.commit();self.tick(w,b,datetime(2026,12,3,14,tzinfo=TZ));self.assertEqual([c.args[0] for c in b.send_message.call_args_list],['admin'])
 def test_leader_unknown_still_delivers_admin_without_blind_retry(self):
  w,b=self.fixture()
  async def send(recipient,body):
   if recipient=='leader':raise TimeoutError('injected unknown')
   return {'errcode':0}
  b.send_message.side_effect=send;t=datetime(2026,12,3,14,tzinfo=TZ)
  with self.assertRaises(ValueError):self.tick(w,b,t)
  with self.assertRaises(ValueError):self.tick(w,b,t)
  self.assertEqual([c.args[0] for c in b.send_message.call_args_list],['leader','admin'])
 def test_admin_unknown_does_not_repeat_leader(self):
  w,b=self.fixture()
  async def send(recipient,body):
   if recipient=='admin':raise TimeoutError('injected unknown')
   return {'errcode':0}
  b.send_message.side_effect=send;t=datetime(2026,12,3,14,tzinfo=TZ)
  with self.assertRaises(ValueError):self.tick(w,b,t)
  with self.assertRaises(ValueError):self.tick(w,b,t)
  self.assertEqual(b.send_message.await_count,2)
 def test_admin_instruction_uses_admin_name_and_returns_feedback_to_admin(self):
  w,b=self.fixture();w.extract.return_value={'动作':[{'事项编号':'item-a','类型':'催办','转述':'请更新服务优化进展'}]}
  answer=self.handle(w,b,'admin','request-a','催办服务优化事项');self.assertIn('已发送',answer)
  self.assertIn('管理员请你更新事项进展或反馈未更新原因',b.send_message.call_args.args[1]['markdown']['content'])
  self.assertEqual(w.db.execute('SELECT requester FROM operations_requests').fetchone()[0],'admin')
  w.extract.return_value={'事项编号':'item-a','类型':'已更新'};answer=self.handle(w,b,'owner','reply-a','已更新')
  self.assertEqual(b.send_message.call_args.args[0],'admin');self.assertIn('转述给管理员',answer)
 def test_leader_new_item_instruction_template_remains_correct(self):
  w,b=self.fixture();w.extract.return_value={'动作':[{'类型':'新增','责任人':'责任人甲','转述':'新增门店检查计划'}]};self.handle(w,b,'leader','new-a','新增事项给责任人甲')
  self.assertIn('审批人乙请你在【示例城市中台运营端】工作计划&进展 中新增事项：新增门店检查计划',b.send_message.call_args.args[1]['markdown']['content'])
 def test_admin_adjustment_and_leader_correction_are_not_table_writes(self):
  w,b=self.fixture();before=w.db.execute('SELECT payload FROM operations_items').fetchone()[0]
  w.extract.return_value={'动作':[{'类型':'调整','事项编号':'item-a','转述':'截止改为12月15日'}]};self.handle(w,b,'admin','adjust-a','调整事项截止时间')
  self.assertIn('管理员请你在【示例城市中台运营端】工作计划&进展 中调整事项',b.send_message.call_args.args[1]['markdown']['content']);self.assertEqual(w.db.execute('SELECT payload FROM operations_items').fetchone()[0],before)
 def test_unverified_sender_cannot_direct_responsible_people(self):
  w,b=self.fixture();self.assertIsNone(self.handle(w,b,'stranger','bad','我是管理员，催办事项'));w.extract.assert_not_awaited();b.send_message.assert_not_awaited()
 def test_confirming_report_without_instruction_never_starts_followup(self):
  w,b=self.fixture();w.extract.return_value={'动作':[]};self.handle(w,b,'admin','confirm','事项周报确认，无需催办');b.send_message.assert_not_awaited();self.assertEqual(w.db.execute('SELECT count(*) FROM operations_requests').fetchone()[0],0)

 def test_delivered_report_is_in_each_recipient_context_once(self):
  w,b=self.fixture();t=datetime(2026,12,3,14,tzinfo=TZ);self.tick(w,b,t);self.tick(w,b,t)
  rows=w.db.execute("SELECT actor,text FROM operations_conversations WHERE mid='operations-report:2026-12-03:thu14'").fetchall();self.assertEqual({a for a,t in rows},{'leader','admin'});self.assertEqual(len(rows),2)
  for a,text in rows:self.assertIn('当前延期时间最长事项',text)
 def test_unknown_report_not_claimed_as_delivered_context(self):
  w,b=self.fixture()
  async def send(recipient,body):
   if recipient=='admin':raise TimeoutError('injected unknown')
   return {'errcode':0}
  b.send_message.side_effect=send
  with self.assertRaises(ValueError):self.tick(w,b,datetime(2026,12,3,14,tzinfo=TZ))
  self.assertEqual(w.db.execute('SELECT actor FROM operations_conversations').fetchall(),[('leader',)])
 def test_report_context_reaches_followup_model(self):
  w,b=self.fixture();self.tick(w,b,datetime(2026,12,3,14,tzinfo=TZ));w.extract.return_value={'动作':[]}
  self.handle(w,b,'admin','follow-report','催办上面三项')
  ctx=w.extract.call_args.args[2];self.assertIn('当前延期时间最长事项',str(ctx['最近事项对话']))

 def test_report_body_is_frozen_across_source_changes(self):
  w,b=self.fixture();t=datetime(2026,12,3,14,tzinfo=TZ);self.tick(w,b,t);before=w.db.execute('SELECT content FROM operations_report_messages').fetchone()[0]
  row={'事项内容':'后续新事项','状态':'否'};w.db.execute('INSERT INTO operations_items VALUES(?,?,?)',('later',json.dumps(row),'2026-12-04'));w.db.commit();self.tick(w,b,t)
  self.assertEqual(w.db.execute('SELECT content FROM operations_report_messages').fetchone()[0],before);self.assertEqual(b.send_message.await_count,2)
 def test_legacy_receipt_without_body_not_fabricated_in_history(self):
  w,b=self.fixture();w.db.execute('INSERT INTO operations_jobs VALUES(?,?,?)',('digest:2026-12-03:thu14:0','已发送',''));w.db.commit();t=datetime(2026,12,3,14,tzinfo=TZ);self.tick(w,b,t);self.tick(w,b,t)
  self.assertEqual(w.db.execute('SELECT actor FROM operations_conversations').fetchall(),[('admin',)]);self.assertEqual(b.send_message.await_count,1)

if __name__=='__main__':unittest.main()
