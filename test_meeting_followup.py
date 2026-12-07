import asyncio,json,sqlite3,unittest
from types import SimpleNamespace as N
from unittest.mock import AsyncMock,patch
from datetime import datetime
from meeting_policy import TZ
class BeforeCutoff(datetime):
 @classmethod
 def now(cls,tz=None):return cls(2026,11,27,12,tzinfo=TZ).astimezone(tz)
from multi_meetings import handle
from meeting_followup import evidence,prepare,version

class Followups(unittest.TestCase):
 def setUp(self):
  for target in ("multi_meetings.datetime","meeting_policy.datetime"):
   p=patch(target,BeforeCutoff);p.start();self.addCleanup(p.stop)
 def fixture(self):
  db=sqlite3.connect(':memory:');db.execute('CREATE TABLE meetings(id TEXT,week TEXT,owner TEXT,payload TEXT)')
  audit=sqlite3.connect(':memory:');audit.executescript('CREATE TABLE incoming_audit(message_id TEXT,sender TEXT,content TEXT);CREATE TABLE reply_audit(id INTEGER PRIMARY KEY,message_id TEXT,content TEXT,state TEXT,final INTEGER)')
  w=N(db=db,roles={'staff':['提报人']},context_audit=audit)
  self.addCleanup(db.close);self.addCleanup(audit.close);return w
 def add(self,w,name='收缴会',date=None,mid='one'):
  fields={'会议名称':name,'必选参会人':'示例成员006、审批人乙'}
  if date:fields['预期开会时间']=date
  w.extract=AsyncMock(return_value={'会议':[{'字段':fields}]})
  answer=asyncio.run(handle(w,'staff',mid,'新增'+name+('下周一10:30' if date else '下周')))
  w.context_audit.execute('INSERT INTO incoming_audit VALUES(?,?,?)',(mid,'staff','{}'))
  w.context_audit.execute('INSERT INTO reply_audit(message_id,content,state,final) VALUES(?,?,?,1)',(mid,answer,'已发送'));w.context_audit.commit()
 def test_default_time_is_clarified_without_losing_people_or_creating_draft(self):
  w=self.fixture();self.add(w);before=w.db.execute('SELECT payload FROM meeting_drafts_v2').fetchone()[0]
  w.extract=AsyncMock(side_effect=AssertionError('ambiguous default must not need a model write proposal'))
  answer=asyncio.run(handle(w,'staff','two','按照默认时间'))
  self.assertIn('示例成员006、审批人乙',answer);self.assertIn('默认时长',answer)
  self.assertEqual(w.db.execute('SELECT payload FROM meeting_drafts_v2').fetchone()[0],before)
 def test_short_confirmation_binds_only_last_sent_meeting_and_preserves_other_draft(self):
  w=self.fixture();self.add(w);self.add(w,'经营会','2026-11-30 10:30','two')
  w.extract=AsyncMock(return_value={'会议':[{'字段':{},'名称确认':True}]})
  answer=asyncio.run(handle(w,'staff','three','确认'))
  self.assertIn('经营会',answer);self.assertEqual(w.db.execute('SELECT name_checked FROM meeting_drafts_v2 ORDER BY id').fetchall(),[(0,),(1,)])
  self.assertEqual(w.db.execute('SELECT COUNT(*) FROM meeting_drafts_v2').fetchone()[0],2)
  self.assertEqual(w.db.execute('SELECT COUNT(*) FROM meeting_submissions').fetchone()[0],1)
  data=w.extract.call_args.args[2];self.assertEqual(data['程序定位对象']['草稿编号'],2);self.assertIn('上轮已发送回复',data['追问关联证据'])
 def test_no_object_short_reply_does_not_create_model_invented_meeting(self):
  w=self.fixture();w.extract=AsyncMock(side_effect=AssertionError('must not ask model to invent an object'))
  answer=asyncio.run(handle(w,'staff','empty','确认'))
  self.assertIn('哪场会议',answer);self.assertEqual(w.db.execute('SELECT COUNT(*) FROM meeting_drafts_v2').fetchone()[0],0)
 def test_stale_question_and_stale_model_version_are_rejected(self):
  w=self.fixture();self.add(w,'经营会','2026-11-30 10:30')
  current=version(w.db,1)
  w.db.execute("INSERT INTO meeting_draft_revisions VALUES(1,?,'{}','external')",(current+1,));w.db.commit()
  target,error=prepare(evidence(w.db,w.context_audit,'staff'),'确认');self.assertIsNone(target);self.assertIn('最新',error)
  w.extract=AsyncMock(return_value={'会议':[{'草稿编号':1,'草稿版本':0,'名称确认':True,'字段':{}}]})
  answer=asyncio.run(handle(w,'staff','stale','确认经营会这个名称'))
  self.assertIn('版本已变化',answer);self.assertEqual(w.db.execute('SELECT name_checked FROM meeting_drafts_v2').fetchone()[0],0)
 def test_confirmation_cannot_hide_date_change_or_cancellation(self):
  for item in ({'字段':{'预期开会时间':'2026-12-01 11:00'},'名称确认':True},{'字段':{},'取消':True}):
   with self.subTest(item=item):
    w=self.fixture();self.add(w,'经营会','2026-11-30 10:30');before=w.db.execute('SELECT payload,state FROM meeting_drafts_v2').fetchone()
    w.extract=AsyncMock(return_value={'会议':[item]});answer=asyncio.run(handle(w,'staff','no','确认'))
    self.assertIn('未修改',answer);self.assertEqual(w.db.execute('SELECT payload,state FROM meeting_drafts_v2').fetchone(),before)
 def test_context_does_not_expose_other_owner_drafts(self):
  w=self.fixture();self.add(w)
  self.assertEqual(evidence(w.db,w.context_audit,'other')['本人会议草稿'],[])
 def test_short_confirmation_cannot_apply_hidden_first_planner_fields(self):
  w=self.fixture();self.add(w,'经营会','2026-11-30 10:30');before=w.db.execute('SELECT payload FROM meeting_drafts_v2').fetchone()[0]
  w.extract=AsyncMock(return_value={'会议':[{'字段':{},'名称确认':True}]})
  answer=asyncio.run(handle(w,'staff','hidden-seed','确认',extracted_fields={'负责人':'其他人'}))
  self.assertIn('未修改',answer);self.assertEqual(w.db.execute('SELECT payload FROM meeting_drafts_v2').fetchone()[0],before)
 def test_time_supplement_is_saved_while_name_question_remains_open(self):
  w=self.fixture();self.add(w)
  w.extract=AsyncMock(return_value={'会议':[{'草稿编号':1,'字段':{'预期开会时间':'2026-12-01 14:00'}}],'待澄清':'名称仍需核对，地点待确认'})
  answer=asyncio.run(handle(w,'staff','time','收缴会补充时间下周二14点'))
  data,checked=w.db.execute('SELECT payload,name_checked FROM meeting_drafts_v2').fetchone();data=json.loads(data)
  self.assertEqual(data['预期开会时间'],'2026-12-01 14:00');self.assertEqual(data['必选参会人'],'示例成员006、审批人乙');self.assertEqual(checked,0);self.assertIn('名称尚待',answer)
