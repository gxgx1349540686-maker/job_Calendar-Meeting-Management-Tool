"""Run the formal delivery executors with local fixtures and intercepted I/O."""
import asyncio,json,sqlite3,sys,tempfile,shutil,unittest
from pathlib import Path
from types import SimpleNamespace as N
from unittest.mock import patch,AsyncMock
ROOT=Path(__file__).resolve().parent;sys.path.insert(0,str(ROOT))
from scheduling_graph import ADMIN,Scheduling
import review_queue,review_attachments,publication_bundle,approval_jobs
WEEK='2026-12-07'

class FormalDelivery(unittest.TestCase):
 def fixture(self):
  tmp=tempfile.TemporaryDirectory(dir=ROOT/'work',ignore_cleanup_errors=True);self.addCleanup(tmp.cleanup);root=Path(tmp.name)
  (root/'templates').mkdir();shutil.copy2(ROOT/'templates/group-message-format.json',root/'templates/group-message-format.json')
  db=sqlite3.connect(':memory:');self.addCleanup(db.close)
  db.executescript('CREATE TABLE meetings(id TEXT PRIMARY KEY,week TEXT,owner TEXT,payload TEXT);CREATE TABLE schedule_runs(week TEXT,revision TEXT,payload TEXT,status TEXT,notice TEXT,PRIMARY KEY(week,revision));CREATE TABLE schedule_admin_confirmations(week TEXT,revision TEXT);')
  meeting={'名称':'示例城市经营复盘会','负责人':'负责人甲','必须参会人':'成员甲','固定时间':WEEK+' 14:00','拟用地点':'会议室','时长分钟':60}
  state={'week':WEEK,'meetings':[['meeting-a',meeting]],'rows':[{'id':'meeting-a','title':'示例城市经营复盘会','date':WEEK,'start':'14:00','end':'15:00','attendees':'成员甲','room':'会议室'}],'blocks':[[WEEK,'BU独立议程','09:00','10:00']],'issues':[],'rules':{}}
  db.execute('INSERT INTO meetings VALUES(?,?,?,?)',('meeting-a',WEEK,'owner-a',json.dumps(meeting,ensure_ascii=False)))
  db.execute('INSERT INTO schedule_runs VALUES(?,?,?,?,?)',(WEEK,'revision-a',json.dumps(state,ensure_ascii=False),'待确认','未发送'))
  db.execute('INSERT INTO schedule_admin_confirmations VALUES(?,?)',(WEEK,'revision-a'));db.commit()
  review_queue.prepare(db,ADMIN,WEEK)
  db.executemany('INSERT INTO review_recipients VALUES(?,?,?,1)',[('部门领导','leader-a','部门领导甲'),('组织负责人','organizer-a','组织负责人甲')]);db.execute('DELETE FROM schedule_review_queue');db.commit();review_queue.prepare(db,ADMIN,WEEK)
  self.messages=[];self.uploads=[];self.upload_failure=False;self.unknown=False
  def cli(args):
   if args[:2]==['media','upload']:
    path=Path(args[-1]);self.assertTrue(path.exists());self.uploads.append(path)
    return {} if self.upload_failure else {'success':True,'media_id':'local-image'}
   self.assertEqual(args[:3],['message','aibot','send'])
   self.messages.append(json.loads(args[-1]))
   if self.unknown:raise TimeoutError('injected unknown result')
   return {'success':True,'msgid':'local-'+str(len(self.messages))}
  return N(db=db,scheduling=Scheduling(root,cli),ledgers={'运营':N(cli=cli)}),state

 def test_reviews_send_bound_text_and_map_to_two_verified_roles(self):
  w,state=self.fixture();review_queue.send(w,ADMIN,WEEK,'revision-a')
  self.assertEqual([(m['chat_id'],m['msg_type']) for m in self.messages],[('leader-a','markdown'),('leader-a','image')])
  self.assertIn('revision-a',self.uploads[0].name)
  review_queue.send(w,ADMIN,WEEK,'revision-a');self.assertEqual(len(self.messages),2)
  w.db.execute("UPDATE schedule_review_queue SET state='已通过' WHERE role='部门领导'");w.db.commit()
  review_queue.send(w,ADMIN,WEEK,'revision-a')
  self.assertEqual([(m['chat_id'],m['msg_type']) for m in self.messages[2:]],[('organizer-a','markdown'),('organizer-a','image')])
  self.assertEqual(self.uploads[0].read_bytes(),self.uploads[1].read_bytes())
  review_queue.send(w,ADMIN,WEEK,'revision-a');self.assertEqual(len(self.messages),4)

 def test_known_upload_failure_recovers_only_missing_image(self):
  w,_=self.fixture();self.upload_failure=True
  review_queue.send(w,ADMIN,WEEK,'revision-a');self.assertEqual(len(self.messages),1)
  self.assertNotEqual(w.db.execute("SELECT state FROM schedule_review_queue WHERE role='部门领导'").fetchone()[0],'已送达待审核')
  self.upload_failure=False;review_queue.send(w,ADMIN,WEEK,'revision-a')
  self.assertEqual([m['msg_type'] for m in self.messages],['markdown','image'])

 def test_unknown_result_never_blindly_repeats(self):
  w,_=self.fixture();self.unknown=True;review_queue.send(w,ADMIN,WEEK,'revision-a');before=len(self.messages)
  review_queue.send(w,ADMIN,WEEK,'revision-a');self.assertEqual(len(self.messages),before)
  self.assertIn('已有本版送审任务',review_queue.prepare(w.db,ADMIN,WEEK))

 def test_review_reminder_also_has_map_and_keeps_formal_interval(self):
  from datetime import datetime,timedelta
  from meeting_policy import TZ
  w,_=self.fixture();review_queue.send(w,ADMIN,WEEK,'revision-a');self.messages.clear()
  job=w.db.execute("SELECT next_at FROM approval_jobs WHERE name='部门领导甲'").fetchone()
  t=datetime.fromisoformat(job[0]);bot=N(send_message=AsyncMock(return_value={'success':True}))
  asyncio.run(approval_jobs.tick(w,bot,t))
  self.assertEqual([m['msg_type'] for m in self.messages],['markdown','image'])
  self.assertEqual(datetime.fromisoformat(w.db.execute("SELECT next_at FROM approval_jobs WHERE name='部门领导甲'").fetchone()[0]),t+timedelta(minutes=15))

 def test_group_text_excludes_bu_but_render_receives_bu(self):
  w,state=self.fixture();observed=[]
  from lead_review import render as actual_render
  def render(state,revision,path,**kw):observed.append(state);actual_render(state,revision,path,**kw)
  with patch('lead_review.render',side_effect=render):publication_bundle.send(w,ADMIN,WEEK,'revision-a','local-publication')
  self.assertEqual([m['msg_type'] for m in self.messages],['markdown','image'])
  text=self.messages[0]['markdown']['content'];self.assertIn('示例城市经营复盘会',text);self.assertNotIn('BU独立议程',text)
  self.assertEqual(observed[0]['blocks'][0][1],'BU独立议程')
  publication_bundle.send(w,ADMIN,WEEK,'revision-a','local-publication');self.assertEqual(len(self.messages),2)

 def test_reviewer_cancellation_is_forwarded_before_claiming_sent(self):
  w,_=self.fixture();review_queue.send(w,ADMIN,WEEK,'revision-a');self.messages.clear()
  w.db.execute("UPDATE schedule_review_queue SET state='已通过'");w.db.commit()
  before=w.db.execute('SELECT payload FROM meetings').fetchone()[0]
  async def extract(*args):return {'修改':[{'会议编号':'meeting-a','变更':{'已取消':True}}]}
  w.extract=extract;bot=N(send_message=AsyncMock(return_value={'errcode':0}))
  import review_feedback
  answer=asyncio.run(review_feedback.handle(w,bot,'organizer-a','cancel-opinion','删除示例城市经营复盘会',ADMIN,parsed={'是审核回复':True,'周次':WEEK,'版本':'revision-a','意见':'修改','说明':'删除示例城市经营复盘会'}))
  self.assertIn('已发送给管理员核对',answer);bot.send_message.assert_awaited_once()
  self.assertIn('删除示例城市经营复盘会',bot.send_message.call_args.args[1]['markdown']['content'])
  self.assertEqual(w.db.execute('SELECT payload FROM meetings').fetchone()[0],before)
  self.assertEqual(w.db.execute('SELECT requester FROM review_change_requests').fetchone()[0],'organizer-a')
  self.assertEqual(len(self.messages),0)

 def test_no_schedule_bu_refresh_is_safe(self):
  from bu_latest_policy import refresh
  db=sqlite3.connect(':memory:');self.addCleanup(db.close);refresh(N(db=db),WEEK)

if __name__=='__main__':unittest.main(verbosity=2)
