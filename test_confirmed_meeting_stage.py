"""2026-11-30 human correction: confirmed open -> pending meeting -> preview."""
import asyncio,json,sqlite3,tempfile,unittest
from pathlib import Path
from types import SimpleNamespace as N
from datetime import datetime
from unittest.mock import AsyncMock,patch
from scheduling_graph import ADMIN,Scheduling
from meeting_policy import TZ
from collection_defaults import record,defaults,question

WEEK='2026-12-07'

class ConfirmedMeetingStage(unittest.TestCase):
 def fixture(self,changes=None):
  folder=Path(self.enterContext(tempfile.TemporaryDirectory()));db=sqlite3.connect(folder/'workflow.db');self.addCleanup(db.close)
  from meeting_intake import initialize
  initialize(db);db.execute('CREATE TABLE meetings(id TEXT PRIMARY KEY,week TEXT,owner TEXT,payload TEXT)');calls=[]
  def cli(args):
   if args[:2]==['media','upload']:
    self.assertTrue(Path(args[-1]).exists());return {'media_id':'isolated-local-image'}
   p=json.loads(args[-1]);self.assertEqual(p['chat_id'],ADMIN);calls.append(p);return {'success':True}
  return N(db=db,extract=AsyncMock(return_value={'变更':changes or {}}),scheduling=Scheduling(folder,cli),ledgers={'运营':N(cli=cli)}),calls,folder
 def opened(self,w,topic,mid='open'):
  with patch('collection_prefill.datetime') as clock:
   clock.now.return_value=datetime(2026,12,4,14,tzinfo=TZ)
   return asyncio.run(record(w,{'topic':topic,'week':WEEK,'collection_actor':'real-'+topic},'通过','需要开会',mid))
 def test_four_defaults_generate_actual_pending_meetings_without_extra_intake_gate(self):
  w,_,_=self.fixture()
  owners={'业务决策会':'负责人乙','收缴会':'示例成员016','人事会':'负责人丙','中台运营会':'审批人乙'}
  for topic in owners:self.opened(w,topic,topic)
  records={json.loads(raw)['名称']:json.loads(raw) for raw, in w.db.execute('SELECT payload FROM meetings')}
  self.assertEqual(set(records),set(owners))
  for topic,owner in owners.items():
   self.assertEqual(records[topic]['负责人'],owner);self.assertEqual(records[topic]['状态'],'待安排')
  self.assertEqual(records['业务决策会']['议题'],['待补充'])
  self.assertEqual(records['人事会']['必须参会人'],'示例成员006、审批人甲、审批人乙、示例成员021、负责人丙、示例成员015')
  self.assertIn('2026-12-10',records['中台运营会']['排会约束']['允许日期']);self.assertEqual(records['中台运营会']['偏好时间'],'上午')
  self.assertFalse(w.db.execute("SELECT 1 FROM sqlite_master WHERE name='schedule_admin_confirmations'").fetchone())
  self.assertFalse(w.db.execute("SELECT 1 FROM sqlite_master WHERE name='native_calendar_links'").fetchone())
  for raw,status in w.db.execute('SELECT fields,status FROM meeting_submissions'):
   p=json.loads(raw);self.assertEqual(status,'待安排');self.assertEqual(p['默认资料核对']['result'],'通过')
 def test_four_pending_meetings_enter_real_preview_with_agenda_pending(self):
  w,calls,folder=self.fixture()
  for topic in ('业务决策会','收缴会','人事会','中台运营会'):self.opened(w,topic,topic)
  w.db.executescript('CREATE TABLE schedule_week_rules(week TEXT,payload TEXT);CREATE TABLE bu_schedule_import(week_start TEXT,meeting_date TEXT,title TEXT,starts TEXT,ends TEXT);')
  w.db.execute('INSERT INTO schedule_week_rules VALUES(?,?)',(WEEK,json.dumps({'BU已核对':True,'可排时段':[{'开始':'09:00','结束':'12:00'},{'开始':'13:40','结束':'18:00'}]})))
  w.db.execute('INSERT INTO bu_schedule_import VALUES(?,?,?,?,?)',(WEEK,'2026-12-11','BU会','09:00','10:00'));w.db.commit()
  from meeting_intake_control import request_schedule
  answer=asyncio.run(request_schedule(w,ADMIN,'map','生成会议地图',WEEK));self.assertIn('已生成并发送图片',answer)
  p=json.loads(w.db.execute('SELECT payload FROM schedule_runs ORDER BY rowid DESC LIMIT 1').fetchone()[0]);self.assertEqual({r['title'] for r in p['rows']},{'业务决策会','收缴会','人事会','中台运营会'})
  self.assertTrue(list((folder/'outputs').glob('*.png')));self.assertEqual(sum(c['msg_type']=='image' for c in calls),1)
 def test_repeated_open_reply_updates_existing_pending_meeting_without_duplicates(self):
  w,_,_=self.fixture();self.opened(w,'收缴会');self.opened(w,'收缴会')
  self.assertEqual(w.db.execute('SELECT count(*) FROM meetings').fetchone()[0],1);self.assertEqual(w.db.execute('SELECT count(*) FROM meeting_submissions').fetchone()[0],1)
 def test_explicit_owner_and_period_changes_override_verified_defaults(self):
  w,_,_=self.fixture({'负责人':'示例成员012','意向日期':'2026-12-11'})
  self.opened(w,'中台运营会');p=json.loads(w.db.execute('SELECT payload FROM meetings').fetchone()[0]);self.assertEqual(p['负责人'],'示例成员012');self.assertEqual(p['偏好时间'],'上午');self.assertEqual(p['排会约束']['允许日期'],['2026-12-11'])
  raw=w.db.execute('SELECT fields FROM meeting_submissions').fetchone()[0];self.assertEqual(json.loads(raw)['默认资料核对']['result'],'待核对')
 def test_explicit_no_does_not_generate_meeting(self):
  w,_,_=self.fixture();asyncio.run(record(w,{'topic':'人事会','week':WEEK,'collection_actor':'real'},'拒绝','不开','no'))
  self.assertEqual(w.db.execute('SELECT count(*) FROM meetings').fetchone()[0],0)
 def test_all_question_defaults_are_concrete_and_match_data_writer(self):
  for topic in ('业务决策会','收缴会','人事会','中台运营会'):
   p=defaults(topic,WEEK);text=question(topic,WEEK)
   for value in (p['负责人'],p['必选参会人'],p['意向日期']+p['意向时段'],str(p['时长分钟'])+'分钟'):self.assertIn(value,text)
   self.assertNotIn('沿用模板',text)

 def test_deadline_owner_explicit_open_without_agenda_generates_pending_meeting(self):
  import approval_jobs
  from unittest.mock import AsyncMock
  w,_,_=self.fixture();approval_jobs.initialize(w.db)
  reference={'kind':'decision_collection','purpose':'decision_owner_check','week':WEEK,'agenda':[]}
  n=approval_jobs.track(w.db,'deadline','owner','负责人乙','是否开展',None,reference)
  row=w.db.execute('SELECT * FROM approval_jobs WHERE id=?',(n,)).fetchone()
  bot=N(send_message=AsyncMock())
  asyncio.run(approval_jobs.apply(w,bot,row,'通过','需要开会','联系人本人回复','explicit-deadline'))
  p=json.loads(w.db.execute('SELECT payload FROM meetings').fetchone()[0]);self.assertEqual(p['状态'],'待安排');self.assertEqual(p['议题'],['待补充']);self.assertEqual(p['负责人'],'负责人乙')

 def test_explicit_rename_keeps_authorized_collection_scope_after_reinitialization(self):
  w,_,_=self.fixture();w.extract.return_value={'变更':{'会议名称':'运营专项会'},'名称已明确更换':True}
  self.opened(w,'中台运营会')
  from meeting_intake import initialize
  initialize(w.db)
  raw,state=w.db.execute('SELECT fields,status FROM meeting_submissions').fetchone()
  self.assertEqual(json.loads(raw)['收集主题'],'中台运营会');self.assertEqual(state,'待核对')
