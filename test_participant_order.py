import asyncio,json,sqlite3,unittest
from datetime import datetime
from types import SimpleNamespace as N
from unittest.mock import AsyncMock,patch
from participant_order import normalize_action,normalize_plan,reorder
from conversation_control import handle as control
from agent_gateway import execute_action
from scheduling_graph import ADMIN
from meeting_policy import TZ

class Ordering(unittest.TestCase):
 def clock(self,stamp='2026-11-27T20:59:59'):
  value=datetime.fromisoformat(stamp).replace(tzinfo=TZ)
  class Clock(datetime):
   @classmethod
   def now(cls,tz=None):return value.astimezone(tz) if tz else value.replace(tzinfo=None)
  return patch('meeting_policy.datetime',Clock)
 def fixture(self,fire=True):
  from multi_meetings import initialize
  from meeting_records import initialize as records,revision
  from meeting_intake import initialize as intake
  db=sqlite3.connect(':memory:');audit=sqlite3.connect(':memory:');self.addCleanup(db.close);self.addCleanup(audit.close)
  db.execute('CREATE TABLE meetings(id TEXT PRIMARY KEY,week TEXT,owner TEXT,payload TEXT)');initialize(db);records(db);intake(db)
  audit.executescript('CREATE TABLE incoming_audit(message_id TEXT,sender TEXT,message_type TEXT,content TEXT,received_at TEXT);CREATE TABLE reply_audit(id INTEGER PRIMARY KEY,message_id TEXT,content TEXT,final INTEGER,state TEXT);')
  for n,name in [(1,'消防安全会' if fire else '其他会议'),(2,'经营会')]:
   p={'会议名称':name,'预期开会时间':'2026-11-30 10:00','必选参会人':'审批人乙、示例成员006、负责人丙','负责人':'示例成员012','负责人来源':'用户明确指定','提报人ID':'owner','提报人':'示例成员012','目标周':'2026-11-30','名称已核对':True}
   raw=json.dumps(p,ensure_ascii=False);db.execute('INSERT INTO meeting_drafts_v2 VALUES(?,?,?,?,?,?)',(n,'owner',raw,1,'已提交','seed-'+str(n)));db.execute('INSERT INTO meeting_submissions(id,sender,kind,fields,status) VALUES(?,?,?,?,?)',(n,'owner','会议提报',raw,'待管理员核对'));db.execute('INSERT INTO meeting_draft_submission VALUES(?,?)',(n,n));revision(db,n,p,'seed')
  db.commit();return N(db=db,roles={'owner':['提报人'],'other':['提报人']},ledgers={},context_audit=audit),audit
 def payload(self,w,n=1):return json.loads(w.db.execute('SELECT payload FROM meeting_drafts_v2 WHERE id=?',(n,)).fetchone()[0])
 def action(self,**kw):return {'工具':'修改会议','会议名称':'消防安全会','变更':{'参会人次序':['示例成员006','审批人乙']},**kw}
 def execute(self,w,action=None,text='调整消防安全会参会人次序为示例成员006、审批人乙',actor='owner'):
  return asyncio.run(execute_action(w,actor,'sort',text,action or self.action(),{'目标周':'2026-11-30'},None))[0]
 def test_bad_display_classification_delegates_business_request(self):
  for level in ('展示修改','获取生成物','需要澄清'):
   w,a=self.fixture();w.extract=AsyncMock(return_value={'层级':level,'对象':'会议日程图'})
   self.assertIsNone(asyncio.run(control(w,a,'owner','m','调整消防安全会参会人次序为示例成员006、审批人乙')))
 def test_explicit_picture_request_keeps_display_permission_boundary(self):
  w,a=self.fixture();w.extract=AsyncMock(return_value={'层级':'展示修改','对象':'会议日程图'})
  answer=asyncio.run(control(w,a,'owner','m','只调整日程图上消防安全会的参会人次序，名单不改'))
  self.assertIn('最高管理员',answer);self.assertEqual(self.payload(w)['必选参会人'],'审批人乙、示例成员006、负责人丙')
 def test_bad_display_tool_is_corrected_and_partial_order_keeps_unlisted_people(self):
  w,_=self.fixture();before=self.payload(w);other=self.payload(w,2)
  with self.clock():answer=self.execute(w,self.action(工具='修改日程展示'))
  after=self.payload(w);self.assertEqual(after['必选参会人'],'示例成员006、审批人乙、负责人丙');self.assertEqual({k:v for k,v in after.items() if k not in ('必选参会人','阶段规则','会议阶段')}, {k:v for k,v in before.items() if k not in ('必选参会人','阶段规则','会议阶段')})
  self.assertEqual(self.payload(w,2),other);self.assertIn('参会人：示例成员006、审批人乙、负责人丙',answer);self.assertEqual(w.db.execute('SELECT COUNT(*) FROM meeting_drafts_v2').fetchone()[0],2)
 def test_model_replacement_candidate_cannot_silently_delete_unlisted_people(self):
  w,_=self.fixture()
  with self.clock():self.execute(w,self.action(变更={'必须参会人':['示例成员006','审批人乙']}))
  self.assertEqual(self.payload(w)['必选参会人'],'示例成员006、审批人乙、负责人丙')
 def test_unknown_requested_person_is_not_added(self):
  w,_=self.fixture();before=self.payload(w)
  with self.clock():answer=self.execute(w,self.action(变更={'参会人顺序':['示例成员006','新同事']}))
  self.assertIn('不在当前',answer);self.assertEqual(self.payload(w),before)
 def test_missing_fire_meeting_is_not_a_picture_permission_error_or_creation(self):
  w,_=self.fixture(fire=False)
  with self.clock():answer=self.execute(w,self.action(工具='修改日程展示'))
  self.assertIn('消防安全会',answer);self.assertIn('没有找到',answer);self.assertNotIn('图片',answer);self.assertEqual(w.db.execute('SELECT COUNT(*) FROM meeting_drafts_v2').fetchone()[0],2)
 def test_missing_name_metadata_matches_only_explicit_existing_name(self):
  w,_=self.fixture();action=self.action(工具='修改日程展示');action.pop('会议名称')
  planned=normalize_plan([action],'调整消防安全会参会人次序为示例成员006、审批人乙')[0]
  with self.clock():self.execute(w,planned)
  self.assertEqual(self.payload(w)['必选参会人'],'示例成员006、审批人乙、负责人丙')
 def test_missing_name_metadata_does_not_pick_unrelated_object(self):
  w,_=self.fixture(fire=False);before=self.payload(w);action=self.action(工具='修改日程展示');action.pop('会议名称')
  with self.clock():answer=self.execute(w,action)
  self.assertIn('没有找到',answer);self.assertEqual(self.payload(w),before)
 def test_explicit_picture_cannot_become_a_business_write_even_with_wrong_tool(self):
  w,_=self.fixture();before=self.payload(w)
  planned=normalize_plan([self.action()],'只调整图片上消防安全会参会人顺序，业务名单不改')[0]
  with self.clock():answer=self.execute(w,planned,text='只调整图片上消防安全会参会人顺序，业务名单不改')
  self.assertIn('仅图片展示',answer);self.assertEqual(self.payload(w),before)
 def test_deadline_and_foreign_owner_guards_still_apply(self):
  for actor,stamp in [('other','2026-11-27T20:00:00'),('owner','2026-11-27T21:00:00')]:
   with self.subTest(actor=actor):
    w,_=self.fixture();before=self.payload(w)
    with self.clock(stamp):self.execute(w,actor=actor)
    self.assertEqual(self.payload(w),before)
 def test_new_meeting_with_initial_name_order_is_not_forced_to_edit(self):
  a=normalize_action({'工具':'会议提报','变更':{'参会人顺序':['示例成员006','审批人乙']}},'新增消防安全会，参会人顺序为示例成员006、审批人乙')
  self.assertEqual(a['工具'],'会议提报');self.assertEqual(a['变更']['必选参会人'],['示例成员006','审批人乙'])
 def test_multi_task_order_scope_does_not_change_another_subtask(self):
  actions=normalize_plan([{'工具':'修改日程展示','请求':'调整消防安全会参会人次序'},{'工具':'修改日程展示','请求':'图片时间地点分行'}],'调整消防安全会参会人次序，同时图片时间地点分行')
  self.assertEqual([a['工具'] for a in actions],['修改会议','修改日程展示'])
 def test_ordering_does_not_turn_a_query_into_a_write(self):
  w,_=self.fixture();before=self.payload(w)
  with self.clock():answer=self.execute(w,text='查看消防安全会参会人顺序')
  self.assertIn('查询未授权改动',answer);self.assertEqual(self.payload(w),before)
 def test_missing_parameters_are_recovered_from_original_instead_of_reasking(self):
  w,_=self.fixture();w.extract=AsyncMock(return_value={'参会人顺序':['示例成员006','审批人乙']})
  with self.clock():answer=self.execute(w,self.action(变更={}))
  self.assertEqual(self.payload(w)['必选参会人'],'示例成员006、审批人乙、负责人丙');w.extract.assert_awaited_once();self.assertIn('参会人：示例成员006、审批人乙、负责人丙',answer)
 def test_source_change_during_semantic_recovery_does_not_overwrite_new_roster(self):
  w,_=self.fixture()
  async def recover(*args,**kw):
   p=self.payload(w);p['必选参会人']='审批人乙、示例成员006、负责人丙、新同事';w.db.execute('UPDATE meeting_drafts_v2 SET payload=? WHERE id=1',(json.dumps(p),));w.db.commit();return {'参会人顺序':['示例成员006','审批人乙']}
  w.extract=AsyncMock(side_effect=recover)
  with self.clock():answer=self.execute(w,self.action(变更={}))
  self.assertIn('已变化',answer);self.assertEqual(self.payload(w)['必选参会人'],'审批人乙、示例成员006、负责人丙、新同事')
 def test_malformed_recovery_candidate_cannot_change_members(self):
  w,_=self.fixture();before=self.payload(w);w.extract=AsyncMock(return_value={'参会人顺序':['示例成员006',None]})
  with self.clock():answer=self.execute(w,self.action(变更={}))
  self.assertIn('未修改',answer);self.assertEqual(self.payload(w),before)
 def test_stage_change_during_semantic_recovery_requires_review(self):
  w,_=self.fixture();before=self.payload(w)
  async def recover(*args,**kw):
   w.db.execute("UPDATE meeting_submissions SET status='已核对' WHERE id=1");w.db.commit();return {'参会人顺序':['示例成员006','审批人乙']}
  w.extract=AsyncMock(side_effect=recover)
  with self.clock():answer=self.execute(w,self.action(变更={}))
  self.assertIn('已纳入排期',answer);self.assertEqual(self.payload(w),before)
 def test_failure_followup_is_not_forced_back_into_editing(self):
  w,a=self.fixture();w.extract=AsyncMock(return_value={'层级':'任务追问'})
  with patch('execution_status.status',return_value='尚未执行'):
   answer=asyncio.run(control(w,a,'owner','m','为什么参会人顺序还没有修改？'))
  self.assertEqual(answer,'尚未执行')
