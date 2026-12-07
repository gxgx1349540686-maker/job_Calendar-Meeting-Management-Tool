import asyncio,json,sqlite3,tempfile,unittest
from pathlib import Path
from datetime import datetime,date,timedelta
from types import SimpleNamespace as N
from unittest.mock import AsyncMock,patch
from scheduling_graph import ADMIN
from meeting_policy import TZ
import meeting_collection,action_review,inquiry_drafts,approval_jobs,operations_automation as ops,operations_rebuild as rebuild

class FormalRules(unittest.TestCase):
 def db(self):
  d=sqlite3.connect(':memory:');self.addCleanup(d.close);return d
 def test_administrator_role_resolves_current_binding_without_renaming_people(self):
  from special_inquiries import contacts
  d=self.db();d.execute('CREATE TABLE verified_contacts(name TEXT,userid TEXT)');d.execute("INSERT INTO verified_contacts VALUES('管理员','other-contact')")
  people=contacts(d);self.assertEqual(people['管理员'],ADMIN);self.assertEqual(people['管理员甲'],ADMIN)
 def test_all_four_only_offer_administrator_review(self):
  d=self.db();meeting_collection.initialize(d);d.execute('CREATE TABLE verified_contacts(name TEXT,userid TEXT)');d.execute("INSERT INTO verified_contacts VALUES('示例成员011','verified-li')");d.commit()
  bot=N(send_message=AsyncMock(return_value={'errcode':0}));t=datetime(2026,12,4,14,tzinfo=TZ)
  asyncio.run(meeting_collection.dispatch(d,bot,ADMIN,t));asyncio.run(meeting_collection.dispatch(d,bot,ADMIN,t))
  rows=d.execute('SELECT kind,payload,state FROM action_reviews').fetchall();self.assertEqual(len(rows),4);self.assertEqual(bot.send_message.await_count,4)
  self.assertEqual({json.loads(r[1])['接收人'] for r in rows},{'负责人丙','负责人乙','审批人乙','示例成员011'})
  self.assertTrue(all(call.args[0]==ADMIN for call in bot.send_message.call_args_list))
  self.assertTrue(all(r[0]=='发起审批请求' and r[2]=='待确认' for r in rows))
  self.assertFalse(d.execute("SELECT 1 FROM sqlite_master WHERE name='approval_jobs'").fetchone())
 def question_fixture(self):
  d=self.db();action_review.initialize(d)
  n=action_review.offer(d,ADMIN,'发起审批请求',{'接收人':'审批人乙','问题':'原始询问','超时默认':None,'关联':{'week':'2026-12-07','topic':'中台运营会','purpose':'meeting_collection'}},'stable-source')
  return d,n
 def test_wording_edits_reuse_original_action_and_send_actual_modified_body(self):
  d,n=self.question_fixture();body='审批人乙您好，请核对中台运营会是否开展。默认周三上午，请直接提出调整。'
  w=N(db=d,extract=AsyncMock(return_value={'意见':[{'编号':n,'决定':'修改','询问正文':body}]}))
  result=asyncio.run(action_review.handle(w,ADMIN,'wording-edit','询问改成这样'))
  self.assertIn(body,result);self.assertEqual(d.execute('SELECT COUNT(*) FROM action_reviews').fetchone()[0],1)
  self.assertFalse(d.execute("SELECT 1 FROM sqlite_master WHERE name='approval_jobs'").fetchone())
  asyncio.run(action_review.execute(w,ADMIN,n,True))
  d.execute("UPDATE approval_jobs SET next_at='2026-12-04T14:00:00+08:00'");d.commit();sent=[]
  def cli(args):sent.append(json.loads(args[-1]));return {'success':True}
  w.ledgers={'运营':N(cli=cli)};bot=N(send_message=AsyncMock(return_value={'errcode':0}))
  asyncio.run(approval_jobs.tick(w,bot,datetime(2026,12,4,14,tzinfo=TZ)))
  self.assertEqual(len(sent),1);self.assertEqual(body,sent[0]['markdown']['content']);self.assertNotIn('原始询问',sent[0]['markdown']['content'])
  asyncio.run(approval_jobs.tick(w,bot,datetime(2026,12,4,14,15,tzinfo=TZ)));self.assertEqual(body,sent[1]['markdown']['content'])
 def test_long_term_template_uses_next_week_data(self):
  d,n=self.question_fixture();template='{会议名称}｜{目标周}\n时间：{默认时间}\n人员：{默认参会人}'
  inquiry_drafts.revise(d,n,'本次正文','edit',template)
  next_week=inquiry_drafts.question(d,'中台运营会','2026-12-14')
  self.assertIn('2026-12-17上午',next_week);self.assertIn('审批人乙',next_week);self.assertNotIn('2026-12-07',next_week)
 def test_no_edit_after_confirmation_and_recipient_scope_preserved(self):
  d,n=self.question_fixture();inquiry_drafts.revise(d,n,'新正文','edit')
  p=json.loads(d.execute('SELECT payload FROM action_reviews').fetchone()[0]);self.assertEqual(p['接收人'],'审批人乙');self.assertEqual(p['关联']['week'],'2026-12-07')
  d.execute("UPDATE action_reviews SET state='已执行'");d.commit()
  with self.assertRaises(ValueError):inquiry_drafts.revise(d,n,'再次覆盖','edit2')
 def test_report_times_and_previous_week(self):
  self.assertIsNone(ops.report_slot(datetime(2026,12,3,13,59,tzinfo=TZ)))
  self.assertEqual(ops.report_slot(datetime(2026,12,3,14,tzinfo=TZ)),('2026-12-03:thu14',date(2026,11,30)))
  self.assertIsNone(ops.report_slot(datetime(2026,11,30,9,59,tzinfo=TZ)))
  self.assertEqual(ops.report_slot(datetime(2026,11,30,10,tzinfo=TZ)),('2026-11-30:mon10',date(2026,11,23)))
  self.assertIsNone(ops.report_slot(datetime(2026,12,5,21,tzinfo=TZ)))
 def test_monday_report_reads_previous_week_progress(self):
  d=self.db();ops.initialize(d)
  p={'事项内容':'阶段工作','责任人':'甲','状态':'待跟进','截止日期':'2026-12-05','_weeks':{'2026-11-23':'上周推进完成方案','2026-11-30':'未填报'}}
  d.execute('INSERT INTO operations_items VALUES(?,?,?)',('stable-id',json.dumps(p),'2026-11-30'));d.commit()
  text=ops.digest(d,date(2026,11,30),report_week=date(2026,11,23));self.assertIn('其中有进展 1 条',text);self.assertIn('2026-11-23至2026-11-29',text);self.assertIn('需持续跟进事项上周无进展0条',text)
 def test_report_delivery_once_per_slot_after_fresh_sync(self):
  d=self.db();ops.initialize(d);w=N(db=d);bot=N(send_message=AsyncMock(return_value={'errcode':0}))
  with patch('operations_automation.synchronize',new=AsyncMock(return_value=0)) as sync,patch('operations_rebuild.tick',new=AsyncMock()):
   t=datetime(2026,11,30,10,tzinfo=TZ);asyncio.run(ops.tick(w,bot,t));asyncio.run(ops.tick(w,bot,t+timedelta(minutes=2)))
   self.assertEqual(bot.send_message.await_count,2);self.assertEqual(sync.await_count,2)
 def test_new_inquiry_is_not_swallowed_by_old_review_progress(self):
  d,n=self.question_fixture();w=N(db=d)
  from meeting_pending_router import understand
  self.assertEqual(asyncio.run(understand(w,ADMIN,'确认发送'))['意图'],'业务请求')
 def test_legacy_direct_collection_job_is_held_before_personal_send(self):
  d=self.db();t=datetime(2026,12,4,14,tzinfo=TZ)
  approval_jobs.track(d,'legacy','recipient','示例成员011','旧直接询问',None,{'kind':'custom','purpose':'meeting_collection','week':'2026-12-07','topic':'收缴会'},current=t)
  cli=unittest.mock.Mock(side_effect=AssertionError('must not send to the person before administrator review'))
  w=N(db=d,ledgers={'运营':N(cli=cli)});bot=N(send_message=AsyncMock(return_value={'errcode':0}))
  asyncio.run(approval_jobs.tick(w,bot,t));asyncio.run(approval_jobs.tick(w,bot,t+timedelta(minutes=1)))
  cli.assert_not_called();self.assertEqual(bot.send_message.await_count,1);self.assertEqual(bot.send_message.call_args.args[0],ADMIN)
  self.assertEqual(d.execute('SELECT state FROM approval_jobs').fetchone()[0],'待管理员确认询问正文')
  self.assertEqual(d.execute('SELECT COUNT(*) FROM action_reviews').fetchone()[0],1)
 def test_registered_body_cannot_be_replaced_without_administrator_approval(self):
  d,n=self.question_fixture();w=N(db=d);asyncio.run(action_review.execute(w,ADMIN,n,True))
  raw=d.execute('SELECT reference FROM approval_jobs').fetchone()[0]
  self.assertTrue(inquiry_drafts.authorized(d,json.loads(raw),'原始询问'));self.assertFalse(inquiry_drafts.authorized(d,json.loads(raw),'擅自替换的询问'))
 def test_unknown_thursday_notice_does_not_emit_friday_duplicate(self):
  import meeting_group_timer as timer
  d=self.db();timer.initialize(d);d.execute("INSERT INTO meeting_registration_dispatch VALUES('2026-12-03','发送结果待核对')");d.commit();bot=N(send_message=AsyncMock())
  asyncio.run(timer.dispatch(d,bot,datetime(2026,12,4,10,tzinfo=TZ)));bot.send_message.assert_not_awaited()

class RebuildRules(unittest.TestCase):
 def fixture(self):
  from test_operations_migration import MemoryCLI
  temp=tempfile.TemporaryDirectory();self.addCleanup(temp.cleanup);root=Path(temp.name);d=sqlite3.connect(':memory:');self.addCleanup(d.close);ops.initialize(d)
  state={'docid':'old','sheet_title':'事项列表'};(root/'ledger-state-test.json').write_text(json.dumps(state),'utf-8');service=MemoryCLI()
  ledger=N(root=root,suffix='-test',title='中台运营事项跟进',command=service.command,ensure=lambda:json.loads((root/'ledger-state-test.json').read_text('utf-8')))
  return N(db=d,ledgers={'运营':ledger}),service,root
 def test_native_migration_waits_for_format_review_before_switch(self):
  w,b,root=self.fixture();rebuild.execute(w,'2026-11-27');self.assertEqual(b.created,1);self.assertEqual(json.loads((root/'ledger-state-test.json').read_text())['docid'],'old');self.assertEqual(w.db.execute('SELECT stage FROM operations_migrations').fetchone()[0],'待格式权限核对')
 def test_unsupported_type_preserves_old_table(self):
  w,b,root=self.fixture();b.docs['old']['sheets'][0]['fields'][0]['field_type']='formula'
  with self.assertRaises(ValueError):rebuild.execute(w,'2026-11-27')
  self.assertEqual(b.created,0);self.assertEqual(json.loads((root/'ledger-state-test.json').read_text())['docid'],'old')
 def test_copy_and_delete_api_are_not_prerequisites_for_migration(self):
  w,b,root=self.fixture();self.assertFalse(hasattr(w,'document_maintenance'));rebuild.execute(w,'2026-11-27');self.assertEqual(b.created,1)
 def test_pending_review_notifies_once_without_blocking_other_jobs(self):
  w,b,root=self.fixture();bot=N(send_message=AsyncMock(return_value={'errcode':0}));t=datetime(2026,11,30,3,tzinfo=TZ)
  asyncio.run(rebuild.tick(w,bot,t));asyncio.run(rebuild.tick(w,bot,t));self.assertEqual(bot.send_message.await_count,1);self.assertEqual(b.created,1)
 def test_rebuild_clock_and_late_start(self):
  self.assertEqual(rebuild.due(datetime(2026,12,4,9,19,tzinfo=TZ)).date(),date(2026,11,27))
  self.assertEqual(rebuild.due(datetime(2026,12,4,9,20,tzinfo=TZ)).date(),date(2026,12,4))
  self.assertEqual(rebuild.due(datetime(2026,12,7,10,tzinfo=TZ)).date(),date(2026,12,4))
