import asyncio,json,sqlite3,unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock
from multi_meetings import handle,submissions
from special_inquiries import request
from scheduling_graph import ADMIN

class StateRegressions(unittest.TestCase):
 def fixture(self):
  db=sqlite3.connect(':memory:');db.execute('CREATE TABLE meetings(id TEXT,week TEXT,owner TEXT,payload TEXT)')
  w=SimpleNamespace(db=db,roles={'staff':['提报人'],ADMIN:['最高级审批员']},ledgers={})
  return w
 def test_identical_new_messages_one_draft_one_submission_and_name_state(self):
  w=self.fixture();fields={'会议名称':'测试经营会','预期开会时间':'2026-11-30 10:30','预计时长':'30分钟','必选参会人':'负责人乙','会议地点':'测试会议室'}
  w.extract=AsyncMock(return_value={'会议':[{'字段':fields}]})
  first=asyncio.run(handle(w,'staff','1','新增经营会，下周一10:30，30分钟，负责人乙参会，地点测试会议室'))
  self.assertIn('待核对',first);self.assertIn('尚待你确认',first)
  self.assertEqual(w.db.execute('SELECT state,name_checked FROM meeting_drafts_v2').fetchone(),('待核对',0))
  asyncio.run(handle(w,'staff','2','同样内容再说一遍'))
  self.assertEqual(w.db.execute('SELECT COUNT(*) FROM meeting_drafts_v2').fetchone()[0],1)
  self.assertEqual(w.db.execute('SELECT COUNT(*) FROM meeting_submissions').fetchone()[0],1)
  n=w.db.execute('SELECT id FROM meeting_drafts_v2').fetchone()[0]
  w.extract=AsyncMock(return_value={'会议':[{'草稿编号':n,'名称确认':True,'字段':{'会议名称':'测试经营会'}}]})
  reply=asyncio.run(handle(w,'staff','3','确认经营会名称'))
  self.assertIn('名称已确认',reply);self.assertEqual(w.db.execute('SELECT state,name_checked FROM meeting_drafts_v2').fetchone(),('待核对',1))
  self.assertEqual(w.db.execute('SELECT COUNT(*) FROM meeting_submissions').fetchone()[0],1)
  self.assertTrue(json.loads(w.db.execute('SELECT fields FROM meeting_submissions').fetchone()[0])['名称已核对']);w.db.close()
 def test_uncertain_or_wrong_name_confirmation_never_mutates(self):
  w=self.fixture();w.extract=AsyncMock(return_value={'会议':[{'字段':{'会议名称':'收缴会','必选参会人':'示例成员006'}}]})
  asyncio.run(handle(w,'staff','1','新增'))
  before=w.db.execute('SELECT payload FROM meeting_drafts_v2').fetchone()[0]
  w.extract=AsyncMock(return_value={'待澄清':'名称不一致','会议':[{'草稿编号':1,'字段':{'会议名称':'经营会'}}]})
  asyncio.run(handle(w,'staff','2','确认经营会'))
  self.assertEqual(w.db.execute('SELECT payload FROM meeting_drafts_v2').fetchone()[0],before)
  w.extract=AsyncMock(return_value={'会议':[{'草稿编号':1,'名称确认':True,'字段':{'会议名称':'经营会'}}]})
  asyncio.run(handle(w,'staff','3','确认经营会'))
  self.assertEqual(w.db.execute('SELECT payload FROM meeting_drafts_v2').fetchone()[0],before);w.db.close()
 def test_other_person_sees_shared_incomplete_data_without_schedule(self):
  w=self.fixture();w.extract=AsyncMock(return_value={'会议':[{'字段':{'会议名称':'收缴会','必选参会人':['示例成员006','审批人乙']}}]})
  asyncio.run(handle(w,'staff','1','新增'))
  week=json.loads(w.db.execute('SELECT payload FROM meeting_drafts_v2').fetchone()[0])['目标周']
  records=submissions(w.db,'other',week)
  self.assertEqual(len(records),1);self.assertEqual(records[0]['参会人'],'示例成员006、审批人乙');self.assertEqual(records[0]['阶段'],'资料待补齐')
  self.assertIsNone(w.db.execute("SELECT 1 FROM sqlite_master WHERE name='schedule_runs'").fetchone());w.db.close()
 def test_collection_inquiry_without_meeting_or_schedule(self):
  w=self.fixture();w.db.execute('CREATE TABLE verified_contacts(name TEXT,userid TEXT)');w.db.execute("INSERT INTO verified_contacts VALUES('示例成员016','test-luo')");w.db.commit();calls=[]
  w.ledgers={'运营':SimpleNamespace(cli=lambda args:(calls.append(args) or {'success':True}))}
  w.extract=AsyncMock(return_value={'请求':[{'会议编号':'','会前征询':True,'接收人姓名':'示例成员016','核对事项':'是否需要开收缴会','问题':'下周是否需要开展收缴会？'}]})
  reply=asyncio.run(request(w,ADMIN,'collect','2026-11-30','向示例成员016询问是否需要收缴会'))
  self.assertEqual(len(calls),1);self.assertEqual(w.db.execute('SELECT state FROM special_inquiries').fetchone()[0],'待回复')
  self.assertEqual(w.db.execute('SELECT COUNT(*) FROM meetings').fetchone()[0],0);w.db.close()

 def test_missing_info_question_does_not_discard_concrete_new_draft(self):
  w=self.fixture();w.extract=AsyncMock(return_value={'意图':'会议提报','会议':[],'待澄清':'请确认名称并补充时间'})
  answer=asyncio.run(handle(w,'staff','missing','下周需要开收缴会，示例成员006参会',extracted_fields={'会议名称':'收缴会','参会人':['示例成员006']}))
  row=json.loads(w.db.execute('SELECT payload FROM meeting_drafts_v2').fetchone()[0]);self.assertEqual(row['必选参会人'],'示例成员006');self.assertIn('预期开会时间',answer);w.db.close()

 def test_model_question_keeps_submitter_and_does_not_invent_responsible(self):
  w=self.fixture();w.extract=AsyncMock(return_value={'意图':'会议提报','会议':[{'字段':{'会议名称':'收缴会','必选参会人':['示例成员006','审批人乙'],'预期开会时间':'下周（2026-11-30当周）','负责人':'管理员甲','排会约束':['下周召开']}}],'对象不明确':False,'待澄清':'请确认名称和时间'})
  asyncio.run(handle(w,'staff','candidate','下周需要开收缴会，参会人示例成员006、审批人乙'))
  raw=w.db.execute('SELECT payload FROM meeting_drafts_v2').fetchone()[0];data=json.loads(raw)
  self.assertNotIn('负责人',data);self.assertEqual(data['必选参会人'],'示例成员006、审批人乙');self.assertNotIn('预期开会时间',data);w.db.close()

 def test_week_only_request_cannot_gain_model_time_or_target_week_annotation(self):
  for candidate in ('下周（目标周2026-11-30）','2026-11-30 10:00','下周一上午'):
   with self.subTest(candidate=candidate):
    w=self.fixture();w.extract=AsyncMock(return_value={'会议':[{'字段':{'会议名称':'收缴会','必选参会人':'示例成员006、审批人乙','预期开会时间':candidate}}]})
    answer=asyncio.run(handle(w,'staff','week-only','下周需要开收缴会，参会人示例成员006、审批人乙'))
    data,state=w.db.execute('SELECT payload,state FROM meeting_drafts_v2').fetchone()
    self.assertNotIn('预期开会时间',json.loads(data));self.assertEqual(state,'草稿');self.assertIn('请补充',answer);w.db.close()
