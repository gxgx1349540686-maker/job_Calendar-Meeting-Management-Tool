import asyncio,json,sqlite3,unittest
from datetime import datetime
from types import SimpleNamespace as N
from unittest.mock import patch
from scheduling_graph import ADMIN
from meeting_policy import TZ
from agent_gateway import execute_action
from durable_plan import run_plan
from meeting_cancel import resume_target_reply,withdraw
from meeting_followup import version

class Cancellation(unittest.TestCase):
 def clock(self,stamp='2026-11-27T20:00:00'):
  value=datetime.fromisoformat(stamp).replace(tzinfo=TZ)
  class Clock(datetime):
   @classmethod
   def now(cls,tz=None):return value.astimezone(tz) if tz else value.replace(tzinfo=None)
  return patch('meeting_policy.datetime',Clock)
 def fixture(self):
  from multi_meetings import initialize
  from meeting_intake import initialize as intake
  from meeting_records import initialize as records,revision
  db=sqlite3.connect(':memory:');audit=sqlite3.connect(':memory:');self.addCleanup(db.close);self.addCleanup(audit.close)
  db.execute('CREATE TABLE meetings(id TEXT PRIMARY KEY,week TEXT,owner TEXT,payload TEXT)');initialize(db);records(db);intake(db)
  audit.executescript('CREATE TABLE incoming_audit(message_id TEXT,sender TEXT,message_type TEXT,content TEXT,received_at TEXT);CREATE TABLE reply_audit(id INTEGER PRIMARY KEY,message_id TEXT,content TEXT,final INTEGER,state TEXT);')
  for n,title in [(1,'测试迟报会'),(2,'测试经营会')]:
   p={'会议名称':title,'预期开会时间':'2026-11-30 10:00','必选参会人':'审批人乙','负责人':'示例成员016','提报人ID':'staff','目标周':'2026-11-30'}
   raw=json.dumps(p,ensure_ascii=False);db.execute('INSERT INTO meeting_drafts_v2 VALUES(?,?,?,?,?,?)',(n,'staff',raw,0,'待核对','seed'+str(n)));db.execute('INSERT INTO meeting_submissions(id,sender,kind,fields,status) VALUES(?,?,?,?,?)',(n,'staff','会议提报',raw,'待管理员核对'));db.execute('INSERT INTO meeting_draft_submission VALUES(?,?)',(n,n));revision(db,n,p,'seed')
  db.commit();return N(db=db,roles={'staff':['提报人'],'other':['提报人']},ledgers={},context_audit=audit),audit
 def execute(self,w,uid='staff',mid='cancel',action=None,text='取消测试迟报会'):
  return asyncio.run(execute_action(w,uid,mid,text,action or {'工具':'取消会议','会议名称':'测试迟报会'},{'目标周':'2026-11-30'},None))[0]
 def state(self,w,n=1):return w.db.execute('SELECT state FROM meeting_drafts_v2 WHERE id=?',(n,)).fetchone()[0]
 def incoming(self,a,mid,text,uid='staff'):
  a.execute('INSERT INTO incoming_audit VALUES(?,?,?,?,?)',(mid,uid,'text',json.dumps({'text':{'content':text}}),'2026-11-27'));a.commit()
 def delivered(self,a,mid,answer):
  a.execute('INSERT INTO reply_audit(message_id,content,final,state) VALUES(?,?,1,?)',(mid,answer,'已发送'));a.commit()
 def waiting(self,w,a):
  self.incoming(a,'ask','取消此次提报')
  answer=asyncio.run(run_plan(w,a,'staff','ask','取消此次提报',[{'工具':'取消会议','动作编号':'1','请求':'取消此次提报'}],{'目标周':'2026-11-30'},None));self.delivered(a,'ask',answer)
  self.assertEqual(w.db.execute("SELECT state FROM agent_plan_actions").fetchone()[0],'待定位');return answer
 def test_withdraw_pending_by_name_keeps_history_and_other_meeting(self):
  w,_=self.fixture()
  with self.clock():answer=self.execute(w)
  self.assertIn('已撤回会议提报',answer);self.assertEqual(self.state(w),'已取消');self.assertEqual(self.state(w,2),'待核对');self.assertEqual(version(w.db,1),2)
  self.assertEqual(w.db.execute('SELECT status FROM meeting_submissions WHERE id=1').fetchone()[0],'已撤回');self.assertEqual(w.db.execute('SELECT COUNT(*) FROM meeting_drafts_v2').fetchone()[0],2)
  from multi_meetings import submissions
  self.assertEqual([r['名称'] for r in submissions(w.db,'staff','2026-11-30')],['测试经营会'])
 def test_draft_and_submitted_both_withdrawable_before_cutoff(self):
  for state in ('草稿','已提交'):
   w,_=self.fixture();w.db.execute('UPDATE meeting_drafts_v2 SET state=? WHERE id=1',(state,));w.db.commit()
   with self.clock():self.execute(w)
   self.assertEqual(self.state(w),'已取消')
 def test_same_source_replay_does_not_change_revision(self):
  w,_=self.fixture()
  with self.clock():first=self.execute(w);second=self.execute(w)
  self.assertEqual(first,second);self.assertEqual(version(w.db,1),2)
 def test_foreign_owner_and_deadline_cannot_withdraw(self):
  for uid,stamp in [('other','2026-11-27T20:00:00'),('staff','2026-11-27T21:00:00')]:
   w,_=self.fixture()
   with self.clock(stamp):self.execute(w,uid)
   self.assertEqual(self.state(w),'待核对');self.assertEqual(version(w.db,1),1)
 def test_admin_explicit_withdrawal_after_deadline_uses_intake_version_guard(self):
  w,_=self.fixture()
  with self.clock('2026-11-27T21:00:00'):self.execute(w,ADMIN)
  self.assertEqual(self.state(w),'已取消')
 def test_admin_can_withdraw_before_deadline(self):
  w,_=self.fixture()
  with self.clock():self.execute(w,ADMIN)
  self.assertEqual(self.state(w),'已取消')
 def test_wrong_explicit_version_cannot_withdraw(self):
  w,_=self.fixture()
  with self.clock():answer=self.execute(w,action={'工具':'取消会议','会议名称':'测试迟报会','草稿版本':0})
  self.assertIn('版本已变化',answer);self.assertEqual(self.state(w),'待核对')
 def test_no_name_does_not_guess_even_single_draft(self):
  w,a=self.fixture();w.db.execute("UPDATE meeting_drafts_v2 SET state='已取消' WHERE id=2");w.db.commit()
  with self.clock():self.waiting(w,a)
  self.assertEqual(self.state(w),'待核对')
 def test_name_in_original_is_used_when_model_omits_it(self):
  w,_=self.fixture()
  with self.clock():self.execute(w,action={'工具':'取消会议'})
  self.assertEqual(self.state(w),'已取消')
 def test_name_reply_resumes_cancel_without_new_draft_and_is_idempotent(self):
  w,a=self.fixture()
  with self.clock():
   self.waiting(w,a);self.incoming(a,'name','测试迟报会');answer=asyncio.run(resume_target_reply(w,a,'staff','name','测试迟报会'));again=asyncio.run(resume_target_reply(w,a,'staff','name','测试迟报会'))
  self.assertEqual(answer,again);self.assertIn('已撤回',answer);self.assertEqual(self.state(w),'已取消');self.assertEqual(version(w.db,1),2);self.assertEqual(w.db.execute('SELECT COUNT(*) FROM meeting_drafts_v2').fetchone()[0],2)
  self.assertEqual(w.db.execute("SELECT state FROM agent_plan_actions a JOIN agent_plans p ON p.id=a.plan WHERE p.source='ask'").fetchone()[0],'已完成')
 def test_wrong_name_then_corrected_reply_keeps_original_task(self):
  w,a=self.fixture()
  with self.clock():
   self.waiting(w,a);self.incoming(a,'wrong','不存在的会');answer=asyncio.run(resume_target_reply(w,a,'staff','wrong','不存在的会'));self.delivered(a,'wrong',answer)
   self.incoming(a,'right','测试迟报会');answer=asyncio.run(resume_target_reply(w,a,'staff','right','测试迟报会'))
  self.assertIn('已撤回',answer);self.assertEqual(self.state(w),'已取消')
 def test_independent_query_and_new_task_are_not_swallowed(self):
  w,a=self.fixture()
  with self.clock():
   self.waiting(w,a)
   for n,text in enumerate(('查看测试迟报会','新增另一场经营会')):
    mid='independent'+str(n);self.incoming(a,mid,text);self.assertIsNone(asyncio.run(resume_target_reply(w,a,'staff',mid,text)))
  self.assertEqual(self.state(w),'待核对')
 def test_reply_after_other_delivered_task_does_not_use_stale_cancel(self):
  w,a=self.fixture()
  with self.clock():
   self.waiting(w,a);self.incoming(a,'query','查询所有会议');self.delivered(a,'query','查询结果');self.incoming(a,'name','测试迟报会')
   self.assertIsNone(asyncio.run(resume_target_reply(w,a,'staff','name','测试迟报会')))
 def test_changed_version_during_wait_requires_new_instruction(self):
  from meeting_records import revision
  w,a=self.fixture()
  with self.clock():
   self.waiting(w,a);p=json.loads(w.db.execute('SELECT payload FROM meeting_drafts_v2 WHERE id=1').fetchone()[0]);p['负责人']='示例成员012';revision(w.db,1,p,'changed');w.db.execute('UPDATE meeting_drafts_v2 SET payload=? WHERE id=1',(json.dumps(p),));w.db.commit();self.incoming(a,'name','测试迟报会')
   answer=asyncio.run(resume_target_reply(w,a,'staff','name','测试迟报会'))
  self.assertIn('已变化',answer);self.assertEqual(self.state(w),'待核对')
 def test_another_sender_or_non_native_child_action_cannot_resume(self):
  w,a=self.fixture()
  with self.clock():
   self.waiting(w,a);self.incoming(a,'name','测试迟报会','other')
   self.assertIsNone(asyncio.run(resume_target_reply(w,a,'staff','name','测试迟报会')));self.assertIsNone(asyncio.run(resume_target_reply(w,a,'staff','name-action-1','测试迟报会')))
 def test_multi_task_cancel_missing_target_does_not_borrow_query_name(self):
  w,a=self.fixture()
  with self.clock():
   asyncio.run(run_plan(w,a,'staff','mixed','取消一场会议，同时查看测试迟报会',[{'工具':'取消会议','动作编号':'1'},{'工具':'提报查询','动作编号':'2','请求':'查看测试迟报会'}],{'目标周':'2026-11-30'},None))
  self.assertEqual(self.state(w),'待核对');self.assertEqual([r[0] for r in w.db.execute('SELECT state FROM agent_plan_actions ORDER BY ordinal')],['待定位','已完成'])
 def test_paused_cancel_task_cannot_resume_by_name(self):
  w,a=self.fixture()
  with self.clock():
   self.waiting(w,a);plan=w.db.execute('SELECT id FROM agent_plans').fetchone()[0];w.db.execute("INSERT INTO agent_plan_controls VALUES(?,'已暂停')",(plan,));w.db.commit();self.incoming(a,'name','测试迟报会')
   self.assertIsNone(asyncio.run(resume_target_reply(w,a,'staff','name','测试迟报会')))
  self.assertEqual(self.state(w),'待核对')
 def test_stage_recheck_prevents_direct_withdrawal_after_admission(self):
  from meeting_edit import resolve
  w,_=self.fixture();target,_=resolve(w.db,'staff','2026-11-30',{'会议名称':'测试迟报会'});w.db.execute("UPDATE meeting_submissions SET status='已核对' WHERE id=1");w.db.commit()
  with self.clock():answer=withdraw(w,'staff','cancel','2026-11-30',target)
  self.assertIn('已纳入排期',answer);self.assertEqual(self.state(w),'待核对')
 def test_withdrawn_submission_not_reused_by_dedup(self):
  from meeting_records import collapse_duplicates
  w,_=self.fixture()
  with self.clock():self.execute(w)
  raw=w.db.execute('SELECT fields FROM meeting_submissions WHERE id=1').fetchone()[0];w.db.execute("INSERT INTO meeting_submissions(id,sender,kind,fields,status) VALUES(3,'staff','会议提报',?,'待管理员核对')",(raw,));w.db.commit();collapse_duplicates(w.db)
  self.assertEqual(w.db.execute('SELECT status FROM meeting_submissions WHERE id=3').fetchone()[0],'待管理员核对')
