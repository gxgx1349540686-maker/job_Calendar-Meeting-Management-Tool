import asyncio,json,sqlite3,tempfile,unittest
from datetime import datetime,timedelta
from pathlib import Path
from types import SimpleNamespace as N
from unittest.mock import AsyncMock,patch
from scheduling_graph import ADMIN,Scheduling
from meeting_policy import TZ
import schedule_preview_flow as flow

WEEK='2026-11-30'

class PreviewFlow(unittest.TestCase):
 def fixture(self,fail=None):
  from meeting_intake import initialize
  root=Path(self.enterContext(tempfile.TemporaryDirectory()));d=sqlite3.connect(root/'workflow.db');self.addCleanup(d.close);initialize(d);d.execute('CREATE TABLE meetings(id TEXT PRIMARY KEY,week TEXT,owner TEXT,payload TEXT)')
  p={'会议名称':'测试经营会','负责人':'示例成员011','提报人':'示例成员011','提报人ID':'owner','预期开会时间':WEEK+' 10:00','预计时长':'30分钟','会议地点':'测试会议室','必选参会人':'负责人乙','目标周':WEEK,'名称已核对':True}
  from meeting_lifecycle import prepare
  p=prepare(p,WEEK,actor=ADMIN,source='fixture-admin-material-confirmation',confirmed=True)
  d.execute("INSERT INTO meeting_submissions(id,sender,kind,fields,status) VALUES(1,'owner','会议提报',?,'待管理员核对')",(json.dumps(p,ensure_ascii=False),));d.commit();calls=[]
  def cli(args):
   if args[:2]==['media','upload']:
    self.assertTrue(Path(args[-1]).exists());return {'media_id':'local-fake-image'}
   p=json.loads(args[-1]);self.assertEqual(p['chat_id'],ADMIN);calls.append(p)
   if fail=='all' or (fail=='image' and p['msg_type']=='image'):raise TimeoutError('injected unknown send')
   return {'success':True}
  w=N(db=d,ledgers={'运营':N(cli=cli)},scheduling=Scheduling(root,cli),extract=AsyncMock());return w,calls,root
 def t(self,n=0):return datetime(2026,11,29,14,tzinfo=TZ)+timedelta(minutes=n)
 def request(self,w):return asyncio.run(flow.request(w,ADMIN,'test-source',WEEK,self.t()))
 def state(self,w):return w.db.execute('SELECT state FROM preview_flows WHERE week=?',(WEEK,)).fetchone()[0]
 def no_bu(self,w,text='下周没有BU安排，你先排示例城市的'):
  w.extract=AsyncMock(return_value={'决定':'本周无BU','目标周':WEEK,'剩余请求':''})
  return asyncio.run(flow.reply(w,ADMIN,'no-bu',text))
 def test_manual_request_first_asks_bu_without_second_approval(self):
  w,calls,_=self.fixture();answer=self.request(w)
  self.assertIn('等待回复',answer);self.assertEqual(self.state(w),'等待BU');self.assertEqual(len(calls),1);self.assertFalse(flow.exists(w.db,'schedule_runs'))
 def test_ignored_imported_bu_does_not_count_as_confirmed_material(self):
  w,calls,_=self.fixture()
  w.db.execute('CREATE TABLE schedule_week_rules(week TEXT PRIMARY KEY,payload TEXT)')
  w.db.execute('INSERT INTO schedule_week_rules VALUES(?,?)',(WEEK,json.dumps({'BU已核对':True,'忽略BU':True})))
  w.db.execute('CREATE TABLE bu_schedule_import(week_start TEXT)')
  w.db.execute('INSERT INTO bu_schedule_import VALUES(?)',(WEEK,));w.db.commit()
  self.assertFalse(flow.bu_confirmed(w.db,WEEK));self.request(w)
  self.assertEqual(self.state(w),'等待BU');self.assertEqual(len(calls),1)
 def test_natural_no_bu_generates_real_image_and_admin_check(self):
  w,calls,root=self.fixture();self.request(w);answer=self.no_bu(w)
  self.assertEqual(self.state(w),'待管理员核对');self.assertIn('已生成并发送图片',answer['reply']);self.assertEqual(sum(p['msg_type']=='image' for p in calls),1)
  paths=list((root/'outputs').glob('*.png'));self.assertTrue(paths)
  from PIL import Image
  with Image.open(paths[0]) as image:self.assertGreater(image.width,1000);self.assertGreater(image.height,100)
  self.assertEqual(w.db.execute('SELECT status FROM meeting_submissions WHERE id=1').fetchone()[0],'待管理员核对')
  self.assertFalse(flow.exists(w.db,'published_versions'));self.assertFalse(flow.exists(w.db,'schedule_admin_confirmations'))
 def test_genuine_same_name_records_wait_for_responsible_check_before_image(self):
  w,calls,root=self.fixture();raw=w.db.execute('SELECT fields FROM meeting_submissions WHERE id=1').fetchone()[0]
  p=json.loads(raw);p['预期开会时间']=WEEK+' 14:30'
  w.db.execute("INSERT INTO meeting_submissions(id,sender,kind,fields,status) VALUES(2,'owner','会议提报',?,'待管理员核对')",(json.dumps(p),));w.db.commit()
  self.request(w);result=self.no_bu(w)
  self.assertEqual(self.state(w),'待同名核对');self.assertIn('同名记录',result['reply']);self.assertFalse(list((root/'outputs').glob('*.png')));self.assertEqual(w.db.execute('SELECT COUNT(*) FROM meeting_submissions').fetchone()[0],2)
 def test_legacy_implicit_responsible_is_pending_without_breaking_image_generation(self):
  w,calls,_=self.fixture();p=json.loads(w.db.execute('SELECT fields FROM meeting_submissions WHERE id=1').fetchone()[0]);p['负责人来源']='默认提报人';p.pop('阶段规则',None);p.pop('会议阶段',None);p.pop('资料核对',None);w.db.execute("UPDATE meeting_submissions SET status='已核对' WHERE id=1");w.db.execute('UPDATE meeting_submissions SET fields=?',(json.dumps(p),));w.db.commit()
  self.request(w);answer=self.no_bu(w);self.assertEqual(self.state(w),'待管理员核对')
  state=json.loads(w.db.execute('SELECT payload FROM schedule_runs').fetchone()[0]);self.assertFalse(dict(state['meetings'])['submission-1'].get('负责人'));self.assertIn('已生成并发送图片',answer['reply'])
 def test_uncertain_language_cannot_become_no_bu_even_with_bad_candidate(self):
  w,calls,_=self.fixture();self.request(w);self.no_bu(w,'还没拿到，不知道有没有')
  self.assertEqual(self.state(w),'等待BU');self.assertEqual(len(calls),1)
 def test_older_material_not_saved_and_waiting_continues(self):
  from bu_image import preview
  w,calls,_=self.fixture();self.request(w);w.extract=AsyncMock(return_value={'周一日期':'2026-11-23','会议':[{'日期':'2026-11-23','名称':'BU例会','开始':'11:00','结束':'12:00'}],'待核对':[]})
  with patch('bu_image.recognize',return_value=[[[0,0],'2026-11-23当周BU日程',1]]):answer=asyncio.run(preview(w,b'fake',expected_week=WEEK))
  self.assertIn('周次不符',answer);self.assertEqual(self.state(w),'等待BU');self.assertFalse(flow.exists(w.db,'bu_schedule_import'));self.assertFalse(flow.exists(w.db,'bu_image_drafts'));self.assertEqual(len(calls),1)
 def test_model_cannot_relabel_older_ocr_as_current_week(self):
  from bu_image import preview
  w,_,_=self.fixture();self.request(w);w.extract=AsyncMock(return_value={'周一日期':WEEK,'会议':[{'日期':WEEK,'名称':'BU例会','开始':'11:00','结束':'12:00'}],'待核对':[],'来源日期证据':['2026-11-23']})
  with patch('bu_image.recognize',return_value=[[[0,0],'2026-11-23',1]]):answer=asyncio.run(preview(w,b'fake',expected_week=WEEK))
  self.assertIn('日期证据',answer);self.assertFalse(flow.exists(w.db,'bu_schedule_import'));self.assertEqual(self.state(w),'等待BU')
 def test_current_bu_preview_then_natural_confirmation_generates_image(self):
  from bu_image import preview
  w,calls,_=self.fixture();self.request(w);w.extract=AsyncMock(return_value={'周一日期':WEEK,'会议':[{'日期':WEEK,'名称':'BU例会','开始':'11:00','结束':'12:00'}],'待核对':[],'来源日期证据':[WEEK]})
  with patch('bu_image.recognize',return_value=[[[0,0],WEEK,1]]):asyncio.run(preview(w,b'fake',expected_week=WEEK))
  self.assertEqual(self.state(w),'BU材料待核对');self.assertFalse(flow.exists(w.db,'bu_schedule_import'))
  w.extract=AsyncMock(return_value={'决定':'确认本周预览','目标周':WEEK,'剩余请求':''});answer=asyncio.run(flow.reply(w,ADMIN,'confirm','这张下周的表没问题，可以用了'))
  self.assertEqual(self.state(w),'待管理员核对');self.assertEqual(w.db.execute('SELECT week_start FROM bu_schedule_import').fetchone()[0],WEEK);self.assertIn('已生成',answer['reply'])
 def test_old_pending_preview_cannot_be_confirmed_into_active_week(self):
  from bu_image import save_preview,confirm
  w,_,_=self.fixture();self.request(w);v=save_preview(w.db,'2026-11-23',[('2026-11-23','旧会','10:00','11:00')],[])
  self.assertIn('未录入历史',confirm(w.db,'2026-11-23',v));self.assertFalse(flow.exists(w.db,'bu_schedule_import'))
 def test_timer_three_attempts_sunday_seventeen_default_and_idempotent_scan(self):
  w,calls,_=self.fixture();asyncio.run(flow.tick(w,self.t()))
  for n in (15,30):asyncio.run(flow.tick(w,self.t(n)))
  self.assertEqual(len(calls),3);self.assertEqual(self.state(w),'等待BU')
  asyncio.run(flow.tick(w,self.t(180)));self.assertEqual(self.state(w),'待管理员核对');count=len(calls);asyncio.run(flow.tick(w,self.t(181)));self.assertEqual(len(calls),count)
  self.assertEqual(w.db.execute('SELECT bu_state FROM preview_flows').fetchone()[0],'超时默认无BU')
 def test_no_early_timer_but_manual_can_start(self):
  w,calls,_=self.fixture();t=self.t()-timedelta(days=1);asyncio.run(flow.tick(w,t));self.assertEqual(calls,[])
  asyncio.run(flow.request(w,ADMIN,'early',WEEK,t));self.assertEqual(len(calls),1)
 def test_unknown_bu_send_is_not_retried(self):
  w,calls,_=self.fixture('all');self.request(w);asyncio.run(flow.tick(w,self.t(181)));self.assertEqual(len(calls),1);self.assertEqual(self.state(w),'BU询问发送待核对')
 def test_unknown_image_send_never_reports_complete_or_repeats(self):
  w,calls,_=self.fixture('image');self.request(w);answer=self.no_bu(w);self.assertNotEqual(self.state(w),'待管理员核对');self.assertNotIn('已生成并发送图片',answer['reply']);n=len(calls);asyncio.run(flow.tick(w,self.t(181)));self.assertEqual(len(calls),n)
 def test_restart_during_generation_is_unknown_not_replayed(self):
  w,calls,_=self.fixture();self.request(w);w.db.execute("UPDATE preview_flows SET state='生成中'");w.db.commit();asyncio.run(flow.tick(w,self.t(1)));self.assertEqual(self.state(w),'生成结果待核查');self.assertEqual(len(calls),1)
 def test_received_current_material_pauses_default_while_confirmation_pending(self):
  w,calls,_=self.fixture();self.request(w);flow.material_state(w.db,WEEK,'BU材料待核对','等待确认');asyncio.run(flow.tick(w,self.t(181)));self.assertEqual(self.state(w),'BU材料待核对');self.assertEqual(len(calls),1)
 def test_remaining_independent_query_is_preserved(self):
  w,_,_=self.fixture();self.request(w);w.extract=AsyncMock(return_value={'决定':'稍后','目标周':WEEK,'剩余请求':'查询运营事项'})
  r=asyncio.run(flow.reply(w,ADMIN,'mixed','BU晚点给，先查运营事项'));self.assertEqual(r['remaining'],'查询运营事项');self.assertEqual(self.state(w),'等待BU')

 def test_same_bu_answer_is_idempotent_after_image_generated(self):
  w,calls,_=self.fixture();self.request(w);first=self.no_bu(w);count=len(calls);again=asyncio.run(flow.reply(w,ADMIN,'no-bu','下周没有BU安排，你先排示例城市的'))
  self.assertEqual(first,again);self.assertEqual(len(calls),count)
 def test_queued_authorized_preview_resumes_and_asks_bu_once(self):
  from durable_plan import initialize
  w,calls,_=self.fixture();initialize(w.db)
  w.db.execute('INSERT INTO agent_plans VALUES(?,?,?,?,?)',('p',ADMIN,'original','为下周会议生成预览',WEEK));w.db.execute('INSERT INTO agent_plan_actions VALUES(?,?,?,?,?,?,?)',('p','1',0,json.dumps({'工具':'生成排期预览','目标周':WEEK}),'待BU确认','','[]'));w.db.commit()
  asyncio.run(flow.tick(w,self.t()-timedelta(days=1)));self.assertEqual(len(calls),1);self.assertEqual(self.state(w),'等待BU')

 def test_changed_business_inputs_require_new_bu_check_before_regenerating(self):
  w,calls,_=self.fixture();self.request(w);self.no_bu(w);before=len(calls)
  raw=w.db.execute('SELECT payload FROM meetings').fetchone()[0];p=json.loads(raw);p['负责人']='示例成员016';w.db.execute('UPDATE meetings SET payload=?',(json.dumps(p),));w.db.commit()
  asyncio.run(flow.request(w,ADMIN,'new-request',WEEK,self.t(2)));self.assertEqual(self.state(w),'等待BU');self.assertEqual(len(calls),before+1);self.assertEqual(sum(p['msg_type']=='image' for p in calls),1)

 def test_hypothetical_no_bu_example_is_not_an_actual_answer(self):
  w,calls,_=self.fixture();self.request(w);w.extract=AsyncMock(return_value={'决定':'本次忽略BU','目标周':WEEK,'剩余请求':''})
  r=asyncio.run(flow.reply(w,ADMIN,'hypothesis','如果我回复的是没有BU排期，你会怎么处理'))
  self.assertIn('规则说明',r['reply']);self.assertEqual(self.state(w),'等待BU');self.assertEqual(len(calls),1)
