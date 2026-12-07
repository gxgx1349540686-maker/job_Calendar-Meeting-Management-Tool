import asyncio,json,sqlite3,unittest
from datetime import datetime
from types import SimpleNamespace as N
from unittest.mock import AsyncMock,patch
from agent_gateway import execute_action
from meeting_edit import resolve
from meeting_policy import TZ
from scheduling_graph import ADMIN

class Edits(unittest.TestCase):
 def clock(self,stamp='2026-11-27T20:59:59'):
  value=datetime.fromisoformat(stamp).replace(tzinfo=TZ)
  class Clock(datetime):
   @classmethod
   def now(cls,tz=None):return value.astimezone(tz) if tz else value.replace(tzinfo=None)
  return patch('meeting_policy.datetime',Clock)
 def fixture(self,checked=True):
  from multi_meetings import initialize
  from meeting_records import initialize as records,revision
  from meeting_intake import initialize as intake
  db=sqlite3.connect(':memory:');self.addCleanup(db.close)
  db.execute('CREATE TABLE meetings(id TEXT PRIMARY KEY,week TEXT,owner TEXT,payload TEXT)');initialize(db);records(db);intake(db)
  for n,title,time,people in [(1,'测试收缴会','10:00','示例成员006、审批人乙、全体财务BP'),(2,'测试经营会','10:30','负责人乙')]:
   p={'会议名称':title,'预期开会时间':'2026-11-30 '+time,'预计时长':'30分钟','会议地点':'测试会议室','必选参会人':people,'负责人':'示例成员011','负责人来源':'默认提报人','提报人ID':'staff','提报人':'示例成员011','目标周':'2026-11-30','名称已核对':checked}
   raw=json.dumps(p,ensure_ascii=False);db.execute('INSERT INTO meeting_drafts_v2 VALUES(?,?,?,?,?,?)',(n,'staff',raw,int(checked),'已提交' if checked else '待核对','seed-'+str(n)))
   db.execute('INSERT INTO meeting_submissions(id,sender,kind,fields,status) VALUES(?,?,?,?,?)',(n,'staff','会议提报',raw,'待管理员核对'));db.execute('INSERT INTO meeting_draft_submission VALUES(?,?)',(n,n));revision(db,n,p,'seed')
  db.commit();return N(db=db,roles={'staff':['提报人'],'other':['提报人'],ADMIN:['最高级审批员']},extract=AsyncMock(side_effect=AssertionError('structured edit must not call a second model')))
 def edit(self,w,actor='staff',mid='change',**params):
  action={'工具':'修改会议','会议名称':'测试收缴会','变更':{'负责人':'示例成员016'},**params}
  return asyncio.run(execute_action(w,actor,mid,'修改测试收缴会负责人为示例成员016',action,{'目标周':'2026-11-30'},None))[0]
 def payload(self,w,n=1):return json.loads(w.db.execute('SELECT payload FROM meeting_drafts_v2 WHERE id=?',(n,)).fetchone()[0])
 def test_screenshot_request_updates_only_matched_intake_and_preserves_submitter(self):
  for checked in (False,True):
   with self.subTest(checked=checked):
    w=self.fixture(checked);other=self.payload(w,2)
    with self.clock():answer=self.edit(w)
    p=self.payload(w);self.assertEqual(p['负责人'],'示例成员016');self.assertEqual(p['负责人来源'],'用户明确指定');self.assertEqual(p['提报人ID'],'staff');self.assertEqual(p['提报人'],'示例成员011');self.assertEqual(p['必选参会人'],'示例成员006、审批人乙、全体财务BP');self.assertEqual(p['预期开会时间'],'2026-11-30 10:00');self.assertEqual(self.payload(w,2),other)
    self.assertEqual(w.db.execute('SELECT name_checked FROM meeting_drafts_v2 WHERE id=1').fetchone()[0],int(checked));self.assertIn('负责人：示例成员016',answer)
    self.assertEqual(json.loads(w.db.execute('SELECT fields FROM meeting_submissions WHERE id=1').fetchone()[0])['负责人'],'示例成员016');self.assertEqual(w.db.execute('SELECT COUNT(*) FROM meeting_submissions').fetchone()[0],2)
 def test_same_message_edit_is_idempotent_and_receipt_is_verified(self):
  from meeting_followup import version
  from durable_plan import verified_completion
  w=self.fixture()
  with self.clock():
   self.edit(w);before=version(w.db,1);self.edit(w)
  self.assertEqual(version(w.db,1),before);self.assertTrue(verified_completion(w,'staff',{'工具':'修改会议'},'change'));self.assertEqual(w.db.execute('SELECT COUNT(*) FROM meeting_edit_receipts').fetchone()[0],1)
 def test_foreign_submitter_cannot_change_owner(self):
  w=self.fixture();before=self.payload(w)
  with self.clock():answer=self.edit(w,actor='other')
  self.assertIn('仅提报人',answer);self.assertEqual(self.payload(w),before)
 def test_admin_edit_keeps_original_submitter(self):
  w=self.fixture()
  with self.clock():self.edit(w,actor=ADMIN)
  self.assertEqual(self.payload(w)['提报人ID'],'staff');self.assertEqual(w.db.execute('SELECT actor,owner FROM meeting_edit_receipts').fetchone(),(ADMIN,'staff'))
 def test_deadline_at_and_after_blocks_direct_edit_including_admin(self):
  for stamp in ('2026-11-27T21:00:00','2026-11-27T21:00:01'):
   for actor in ('staff',ADMIN):
    with self.subTest(stamp=stamp,actor=actor):
     w=self.fixture();before=self.payload(w)
     with self.clock(stamp):answer=self.edit(w,actor=actor)
     self.assertIn('已过提报截止',answer);self.assertEqual(self.payload(w),before)
 def test_intake_supplement_cannot_bypass_deadline(self):
  from multi_meetings import handle
  w=self.fixture();before=self.payload(w);w.extract=AsyncMock(return_value={'会议':[{'草稿编号':1,'字段':{'负责人':'示例成员016'}}]})
  with self.clock('2026-11-27T21:00:00'):answer=asyncio.run(handle(w,'staff','other-entry','测试收缴会负责人改为示例成员016'))
  self.assertIn('已过提报截止',answer);self.assertEqual(self.payload(w),before)
 def test_stale_version_does_not_write(self):
  w=self.fixture();before=self.payload(w)
  with self.clock():answer=self.edit(w,草稿版本=0)
  self.assertIn('版本已变化',answer);self.assertEqual(self.payload(w),before)
 def test_ambiguous_same_title_asks_for_time_instead_of_repeating_name(self):
  w=self.fixture();p=self.payload(w,2);p['会议名称']='测试收缴会';w.db.execute('UPDATE meeting_drafts_v2 SET payload=? WHERE id=2',(json.dumps(p),));w.db.commit()
  with self.clock():answer=self.edit(w)
  self.assertIn('补充对应的时间',answer);self.assertNotIn('请说明会议名称',answer);self.assertEqual(self.payload(w)['负责人'],'示例成员011')
 def test_scheduled_meeting_resolves_by_name_and_still_requires_review(self):
  w=self.fixture();w.db.execute('INSERT INTO meetings VALUES(?,?,?,?)',('submission-1','2026-11-30','staff',json.dumps({'名称':'测试收缴会','负责人':'示例成员011'})));w.db.commit()
  target,error=resolve(w.db,ADMIN,'2026-11-30',{'会议名称':'测试收缴会'});self.assertIsNone(error);self.assertEqual(target['kind'],'meeting')
  with self.clock():answer=self.edit(w,actor=ADMIN)
  self.assertIn('待核对项',answer);self.assertEqual(json.loads(w.db.execute("SELECT payload FROM meetings WHERE id='submission-1'").fetchone()[0])['负责人'],'示例成员011')
 def test_published_week_does_not_make_every_meeting_official(self):
  w=self.fixture();w.db.executescript('CREATE TABLE published_versions(week TEXT,revision TEXT);CREATE TABLE schedule_runs(week TEXT,revision TEXT,payload TEXT);')
  w.db.execute('INSERT INTO schedule_runs VALUES(?,?,?)',('2026-11-30','formal',json.dumps({'rows':[{'id':'different-meeting'}]})));w.db.execute("INSERT INTO published_versions VALUES('2026-11-30','formal')");w.db.execute('INSERT INTO meetings VALUES(?,?,?,?)',('submission-1','2026-11-30','staff',json.dumps({'名称':'测试收缴会'})));w.db.commit()
  target,error=resolve(w.db,ADMIN,'2026-11-30',{'会议名称':'测试收缴会'});self.assertIsNone(error);self.assertFalse(target['published'])
 def test_missing_name_match_does_not_ask_for_already_provided_name(self):
  w=self.fixture()
  with self.clock():answer=self.edit(w,会议名称='不存在的测试会')
  self.assertIn('目标周或会议时间',answer);self.assertNotIn('请说明会议名称',answer)
 def test_submission_identity_resolves_to_the_linked_unadmitted_draft(self):
  w=self.fixture()
  with self.clock():answer=self.edit(w,会议编号='submission-1')
  self.assertIn('负责人：示例成员016',answer);self.assertEqual(self.payload(w)['负责人'],'示例成员016')
 def test_name_and_id_conflict_cannot_modify_another_meeting(self):
  w=self.fixture();w.db.execute('INSERT INTO meetings VALUES(?,?,?,?)',('scheduled-other','2026-11-30','staff',json.dumps({'名称':'测试经营会','负责人':'示例成员011'})));w.db.commit()
  with self.clock():answer=self.edit(w,actor=ADMIN,会议编号='scheduled-other')
  self.assertIn('不一致',answer);self.assertEqual(w.db.execute('SELECT COUNT(*) FROM sqlite_master WHERE name=?',('action_reviews',)).fetchone()[0],0)
