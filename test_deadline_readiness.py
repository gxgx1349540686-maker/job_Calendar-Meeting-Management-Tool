import asyncio,ast,json,sqlite3,unittest
from pathlib import Path
from datetime import datetime,timedelta
from types import SimpleNamespace as N
from unittest.mock import AsyncMock
import approval_jobs,decision_collection
from meeting_policy import TZ

class FridayReadiness(unittest.TestCase):
 def fixture(self,topics=2):
  from meeting_intake import initialize
  db=sqlite3.connect(':memory:');self.addCleanup(db.close);initialize(db)
  db.executescript('CREATE TABLE meetings(id TEXT PRIMARY KEY,week TEXT,owner TEXT,payload TEXT);CREATE TABLE verified_contacts(name TEXT,userid TEXT);')
  db.execute("INSERT INTO verified_contacts VALUES('示例成员013','reporter')")
  for i in range(topics):
   f={'目标周':'2026-11-30','业务决策会议事项提报':'议题'+str(i+1),'需新增参会人':'默认参会人' if not i else '示例成员006'}
   db.execute("INSERT INTO meeting_submissions(sender,kind,fields,status) VALUES('reporter','业务决策会议事项提报',?,'待核对')",(json.dumps(f),))
  db.commit();sent=[]
  def cli(args):sent.append(json.loads(args[-1]));return {'success':True}
  return N(db=db,ledgers={'运营':N(cli=cli)}),N(send_message=AsyncMock(return_value={'success':True})),sent
 def run(self,*args,**kw):return super().run(*args,**kw)
 def t(self,minute=0):return datetime(2026,11,27,21,tzinfo=TZ)+timedelta(minutes=minute)
 def interval(self):return 3 if '每3分钟' in approval_jobs.question_text(1,'姓名','问题',{'说明':'默认'},1) else 15
 def setup_check(self,w,b):asyncio.run(decision_collection.tick(w,b,self.t()));return w.db.execute('SELECT * FROM approval_jobs').fetchone()
 def saved(self,w):return [json.loads(r[0]) for r in w.db.execute("SELECT fields FROM meeting_submissions WHERE kind='会议提报'")]
 def test_test_and_main_scheduler_both_await_friday_hook(self):
  tree=ast.parse(Path(__file__).with_name('app.py').read_text(encoding='utf-8'))
  schedule=next(n for n in ast.walk(tree) if isinstance(n,ast.AsyncFunctionDef) and n.name=='schedule')
  self.assertTrue(any(isinstance(n,ast.Await) and isinstance(n.value,ast.Call) and isinstance(n.value.func,ast.Name) and n.value.func.id=='decision_tick' for n in ast.walk(schedule)))
 def test_before_cutoff_no_job_at_cutoff_single_job(self):
  w,b,_=self.fixture();asyncio.run(decision_collection.tick(w,b,self.t()-timedelta(seconds=1)))
  self.assertFalse(w.db.execute("SELECT 1 FROM sqlite_master WHERE name='decision_weekly_checks'").fetchone())
  self.setup_check(w,b);asyncio.run(decision_collection.tick(w,b,self.t()+timedelta(seconds=1)))
  self.assertEqual(w.db.execute('SELECT COUNT(*) FROM approval_jobs').fetchone()[0],1)
 def test_zero_agenda_still_reports_owner_without_creating_meeting(self):
  w,b,_=self.fixture(0);asyncio.run(decision_collection.tick(w,b,self.t()))
  self.assertEqual(w.db.execute('SELECT COUNT(*) FROM decision_weekly_checks').fetchone()[0],1);self.assertEqual(self.saved(w),[])
  self.assertIn('尚无事项提报',w.db.execute('SELECT question FROM approval_jobs').fetchone()[0])
 def test_summary_question_is_field_based_without_json_or_account(self):
  w,b,_=self.fixture();job=self.setup_check(w,b);question=job[4]
  for field in ('目标周：2026-11-30','会议负责人：负责人乙','事项1：议题1','事项提报人：示例成员013','新增参会人：示例成员006'):self.assertIn(field,question)
  self.assertNotIn('reporter',question);self.assertNotIn('[{',question)
 def test_three_attempts_and_default_only_collection(self):
  w,b,sent=self.fixture();self.setup_check(w,b);step=self.interval()
  for n in (0,step,step*2):asyncio.run(approval_jobs.tick(w,b,self.t(n)))
  self.assertEqual(len(sent),3);self.assertEqual(self.saved(w),[])
  asyncio.run(approval_jobs.tick(w,b,self.t(step*3)));asyncio.run(approval_jobs.tick(w,b,self.t(step*4)))
  saved=self.saved(w);self.assertEqual(len(saved),1);self.assertEqual(saved[0]['负责人'],'负责人乙');self.assertEqual(saved[0]['预期开会时间'],'2026-11-30下午');self.assertEqual(saved[0]['预计时长'],'60分钟');self.assertEqual(saved[0]['议题'],['议题1','议题2']);self.assertEqual(w.db.execute('SELECT COUNT(*) FROM meetings').fetchone()[0],1)
 def test_topic_duration_floor_and_twenty_minutes_per_topic(self):
  w,b,_=self.fixture(4);job=self.setup_check(w,b);decision_collection.materialize(w.db,json.loads(job[6]));self.assertEqual(self.saved(w)[0]['预计时长'],'80分钟')
 def test_admin_change_reply_preserves_date_place_topics_and_owner(self):
  w,b,sent=self.fixture();job=self.setup_check(w,b)
  w.extract=AsyncMock(side_effect=[{'回复':[{'编号':job[0],'决定':'通过','说明':'名称确认'}]},{'变更':{'预期开会时间':'2026-12-01 10:00','会议地点':'测试会议室'}}])
  text='会议名称确认，时间意向调整为下周二10:00，地点测试会议室。'
  answer=asyncio.run(approval_jobs.handle(w,b,job[2],'reply',text));p=self.saved(w)[0]
  self.assertEqual(p['预期开会时间'],'2026-12-01 10:00');self.assertEqual(p['会议地点'],'测试会议室');self.assertEqual(p['负责人'],'负责人乙');self.assertEqual(len(p['议题来源']),2);self.assertIn('修订提报已保存',answer)
  self.assertEqual(w.db.execute('SELECT COUNT(*) FROM decision_collection_revisions').fetchone()[0],1)
  asyncio.run(approval_jobs.tick(w,b,self.t(50)));self.assertEqual(sent,[]);self.assertEqual(len(self.saved(w)),1)
 def test_invalid_time_candidate_retains_reply_and_no_default_write(self):
  w,b,_=self.fixture();job=self.setup_check(w,b);w.extract=AsyncMock(side_effect=[{'回复':[{'编号':job[0],'决定':'修改'}]},{'变更':{'预期开会时间':'2026-12-07 10:00'}}])
  answer=asyncio.run(approval_jobs.handle(w,b,job[2],'reply','调整时间到周二10:00'))
  self.assertIn('未使用默认值覆盖',answer);self.assertEqual(self.saved(w),[]);self.assertEqual(w.db.execute('SELECT state FROM approval_jobs').fetchone()[0],'待补充')
 def test_schema_rejects_owner_or_publication_change(self):
  w,b,_=self.fixture();job=self.setup_check(w,b);w.extract=AsyncMock(side_effect=[{'回复':[{'编号':job[0],'决定':'修改'}]},{'变更':{'负责人':'管理员甲','已发布':True}}])
  asyncio.run(approval_jobs.handle(w,b,job[2],'reply','修改时间'))
  self.assertEqual(self.saved(w),[])
 def test_changed_reference_during_candidate_recovery_does_not_write(self):
  w,b,_=self.fixture();job=self.setup_check(w,b)
  async def extract(prompt,*args,**kw):
   if prompt.startswith('理解本轮'):return {'回复':[{'编号':job[0],'决定':'修改'}]}
   w.db.execute('UPDATE approval_jobs SET reference=? WHERE id=?',(json.dumps({'kind':'decision_collection','week':'2026-12-07','agenda':[]}),job[0]));w.db.commit();return {'变更':{'预期开会时间':'2026-12-01 10:00'}}
  w.extract=extract;answer=asyncio.run(approval_jobs.handle(w,b,job[2],'reply','修改时间到下周二10点'))
  self.assertIn('已变化',answer);self.assertEqual(self.saved(w),[])
 def test_conditional_reply_is_not_default_approval(self):
  w,b,_=self.fixture();job=self.setup_check(w,b);w.extract=AsyncMock(return_value={'回复':[{'编号':job[0],'决定':'通过'}]})
  asyncio.run(approval_jobs.handle(w,b,job[2],'reply','如果示例成员006有空再通过，先不要提报'))
  self.assertEqual(self.saved(w),[]);w.extract.assert_awaited_once()
