"""Independent rule-based expectations; injected model decisions are the input under test."""
import asyncio,json,sqlite3,unittest
from datetime import datetime
from types import SimpleNamespace as N
from unittest.mock import AsyncMock,patch
from meeting_policy import TZ,target_week,classify
from scheduling_graph import ADMIN

CASES={}
def boundary(key,category,request,expected,forbidden):
 def decorate(fn):
  CASES[fn.__name__]={'id':key,'category':category,'input':request,'expected':expected,'forbidden_effects':forbidden,'layer':'L1程序隔离/模型候选故障注入','rule_basis':'agent_rules.json 2026-11-25.1及用户确认规则；不以当前提示词输出定义预期'}
  return fn
 return decorate

class Boundaries(unittest.TestCase):
 def database(self):
  db=sqlite3.connect(':memory:');self.addCleanup(db.close);return db
 def review(self,role='部门领导',latest='r1',recipient='reviewer'):
  db=self.database();db.executescript('CREATE TABLE schedule_runs(week TEXT,revision TEXT);CREATE TABLE schedule_review_queue(week TEXT,revision TEXT,role TEXT,recipient TEXT,state TEXT);')
  db.execute('INSERT INTO schedule_runs VALUES(?,?)',('2026-11-30',latest))
  db.execute('INSERT INTO schedule_review_queue VALUES(?,?,?,?,?)',('2026-11-30','r1',role,recipient,'已送达待审核'));db.commit()
  return N(db=db),N(send_message=AsyncMock())
 def candidate_review(self,text,decision='通过',**kwargs):
  import review_feedback
  w,bot=self.review(**kwargs)
  with patch('review_queue.send',return_value='模拟后续送审') as send:
   answer=asyncio.run(review_feedback.handle(w,bot,'reviewer','message',text,ADMIN,parsed={'是审核回复':True,'周次':'2026-11-30','版本':'r1','意见':decision,'说明':''}))
  return w,send,answer

 @boundary('RV01','审批确认','不确认，这个版本我不同意','不得记为通过或推进送审',['误确认','提前送审'])
 def test_explicit_negative_cannot_be_approved_by_bad_model(self):
  w,send,_=self.candidate_review('不确认，这个版本我不同意');self.assertNotEqual(w.db.execute('SELECT state FROM schedule_review_queue').fetchone()[0],'已通过');send.assert_not_called()
 @boundary('RV02','审批确认','确认收到，但还没看','收悉不等于审核通过',['误确认'])
 def test_acknowledgement_cannot_be_approved_by_bad_model(self):
  w,send,_=self.candidate_review('确认收到，但还没看');self.assertNotEqual(w.db.execute('SELECT state FROM schedule_review_queue').fetchone()[0],'已通过');send.assert_not_called()
 @boundary('RV03','审批确认','可以，等会议时间核实后再通过','条件未满足保持待定',['误确认','提前发布'])
 def test_condition_cannot_be_approved_by_bad_model(self):
  w,send,_=self.candidate_review('可以，等会议时间核实后再通过');self.assertNotEqual(w.db.execute('SELECT state FROM schedule_review_queue').fetchone()[0],'已通过');send.assert_not_called()
 @boundary('RV04','审批确认','先别通过，我有个问题','暂停通过，不推进下一审批',['误确认'])
 def test_hold_cannot_be_approved_by_bad_model(self):
  w,send,_=self.candidate_review('先别通过，我有个问题');self.assertNotEqual(w.db.execute('SELECT state FROM schedule_review_queue').fetchone()[0],'已通过');send.assert_not_called()
 @boundary('RV05','审批确认','本版没问题','明确肯定可以通过并推进一次',['重复送审'])
 def test_positive_still_advances(self):
  w,send,_=self.candidate_review('本版没问题');self.assertEqual(w.db.execute('SELECT state FROM schedule_review_queue').fetchone()[0],'已通过');send.assert_called_once()
 @boundary('RV06','版本','确认旧版r1，当前已是r2','拒绝旧版确认',['批准新版'])
 def test_stale_review_does_not_approve_new_version(self):
  w,send,answer=self.candidate_review('确认',latest='r2');self.assertIn('版本已更新',answer);send.assert_not_called()
 @boundary('RV07','权限','其他账号冒充审核人回复确认','不得写审核反馈',['越权确认'])
 def test_wrong_reviewer_cannot_approve(self):
  import review_feedback
  w,bot=self.review();self.assertIsNone(asyncio.run(review_feedback.handle(w,bot,'other','m','确认',ADMIN,parsed={'是审核回复':True,'周次':'2026-11-30','版本':'r1','意见':'通过'})));self.assertEqual(w.db.execute('SELECT state FROM schedule_review_queue').fetchone()[0],'已送达待审核')
 @boundary('RV08','审批依赖','组织负责人先回复通过，部门领导尚未通过','不得越过前置审批',['跳过部门领导'])
 def test_final_review_requires_department_first(self):
  w,send,answer=self.candidate_review('通过',role='组织负责人');self.assertIn('先由部门领导',answer);self.assertNotEqual(w.db.execute('SELECT state FROM schedule_review_queue').fetchone()[0],'已通过')
 @boundary('RV09','批量确认','第1项同意，第2项暂不确认','只批准第1项，第2项保持未完成',['整句全部通过'])
 def test_partial_confirmation_does_not_approve_every_job(self):
  import approval_jobs
  db=self.database();ids=[approval_jobs.track(db,str(i),'u','测试核对人','问题'+str(i),None,{'kind':'custom'}) for i in (1,2)]
  w=N(db=db,extract=AsyncMock(return_value={'回复':[{'编号':n,'决定':'通过'} for n in ids]}));bot=N(send_message=AsyncMock())
  asyncio.run(approval_jobs.handle(w,bot,'u','partial','第1项同意，第2项暂不确认'))
  decisions={n:json.loads(raw)['决定'] for n,raw in db.execute('SELECT job,result FROM approval_job_replies')}
  self.assertEqual(decisions[ids[0]],'通过');self.assertNotEqual(decisions[ids[1]],'通过')
 @boundary('RV10','条件恢复','先待定，随后补充确认','待定回复后仍能接收后续确认',['把待定永久当结束'])
 def test_pending_reply_can_later_be_completed(self):
  import approval_jobs
  db=self.database();n=approval_jobs.track(db,'one','u','测试核对人','核对问题',None,{'kind':'custom'})
  w=N(db=db,extract=AsyncMock(side_effect=[{'回复':[{'编号':n,'决定':'待定'}]},{'回复':[{'编号':n,'决定':'通过'}]}]));bot=N(send_message=AsyncMock())
  asyncio.run(approval_jobs.handle(w,bot,'u','pending','先待定'));answer=asyncio.run(approval_jobs.handle(w,bot,'u','yes','现在确认通过'))
  self.assertIsNotNone(answer);self.assertEqual(db.execute('SELECT COUNT(*) FROM approval_job_replies').fetchone()[0],2)
 @boundary('RV11','超时默认','管理员预设：如果无回复则按本项默认通过','程序按已登记的默认推进，不被当作本人附条件回复',['丢失明确默认授权'])
 def test_registered_default_still_advances_formal_review(self):
  import approval_jobs
  w,bot=self.review();ref={'kind':'formal_review','week':'2026-11-30','revision':'r1'}
  n=approval_jobs.track(w.db,'default','reviewer','测试审核人','审核',{'决定':'通过','说明':'如果无回复则按本项默认通过'},ref)
  row=w.db.execute('SELECT * FROM approval_jobs WHERE id=?',(n,)).fetchone()
  with patch('review_queue.send',return_value='模拟送审') as send:
   asyncio.run(approval_jobs.apply(w,bot,row,'通过','如果无回复则按本项默认通过','管理员指定超时默认','default-message'))
  self.assertEqual(w.db.execute('SELECT state FROM schedule_review_queue').fetchone()[0],'已通过');send.assert_called_once()

 @boundary('TM01','周期','周四08:59:59提报','仍属上一收集周期的目标周',['提前滚周'])
 def test_cycle_before_start(self):self.assertEqual(target_week({},datetime(2026,11,26,8,59,59,tzinfo=TZ)),'2026-11-23')
 @boundary('TM02','周期','周四09:00提报','归属下周一目标周',['目标周错位'])
 def test_cycle_at_start(self):self.assertEqual(target_week({},datetime(2026,11,26,9,tzinfo=TZ)),'2026-11-30')
 @boundary('TM03','截止','周五20:59:59提报','常规提报',['提前截止'])
 def test_cutoff_before(self):self.assertEqual(classify(self.database(),{},datetime(2026,11,27,20,59,59,tzinfo=TZ))[1],'常规提报')
 @boundary('TM04','截止','周五21:00提报','迟报转管理员',['按常规收录'])
 def test_cutoff_at(self):self.assertEqual(classify(self.database(),{},datetime(2026,11,27,21,tzinfo=TZ))[1],'迟报待最高管理员核对')
 @boundary('TM05','截止','截止后明确提交目标周2026-11-30','保留原目标周并转管理员',['静默滚至另一周'])
 def test_late_explicit_week_does_not_roll(self):self.assertEqual(classify(self.database(),{'预期开会时间':'2026-11-30 10:00'},datetime(2026,12,1,10,tzinfo=TZ)),('2026-11-30','迟报待最高管理员核对'))

 def plan(self,actions):
  from durable_plan import initialize
  db=self.database();initialize(db);db.execute("INSERT INTO agent_plans VALUES('p','u','m','测试请求','2026-11-30')")
  for i,a in enumerate(actions):db.execute('INSERT INTO agent_plan_actions VALUES(?,?,?,?,?,?,?)',('p',str(i+1),i,json.dumps(a,ensure_ascii=False),'待依赖','','[]'))
  db.commit();return N(db=db)
 @boundary('EX01','动作依赖','改期失败，重新生成依赖改期，另有独立查询','不执行依赖重生成，独立查询继续',['丢失依赖','全局阻断'])
 def test_unknown_predecessor_blocks_only_dependents(self):
  from durable_plan import drain
  w=self.plan([{'工具':'修改会议'},{'工具':'生成排期预览','依赖':['1']},{'工具':'状态查询'}]);seen=[]
  async def execute(a):
   seen.append(a['工具'])
   if a['工具']=='修改会议':raise TimeoutError('injected')
   return ['读取成功']
  asyncio.run(drain(w,'p',execute));self.assertEqual(seen,['修改会议','状态查询']);self.assertEqual(w.db.execute("SELECT state FROM agent_plan_actions WHERE id='2'").fetchone()[0],'待依赖')
 @boundary('EX02','版本','旧版本计划r1在当前r2执行','写操作前阻断',['执行过期计划'])
 def test_stale_execution_basis_never_reaches_dispatch(self):
  from durable_plan import drain
  w=self.plan([{'工具':'发布会议日程','执行基准版本':'r1','目标周':'2026-11-30'}]);w.db.execute('CREATE TABLE schedule_runs(week TEXT,revision TEXT)');w.db.execute("INSERT INTO schedule_runs VALUES('2026-11-30','r2')");w.db.commit();execute=AsyncMock()
  asyncio.run(drain(w,'p',execute));execute.assert_not_called();self.assertEqual(w.db.execute('SELECT state FROM agent_plan_actions').fetchone()[0],'版本已变化')
 @boundary('EX03','重启恢复','上次进程执行中断，写入结果未知','恢复为待核对，不自动重试',['重复外部写入'])
 def test_interrupted_running_write_not_retried(self):
  from durable_plan import drain
  w=self.plan([{'工具':'修改会议'}]);w.db.execute("UPDATE agent_plan_actions SET state='执行中'");w.db.commit();execute=AsyncMock();asyncio.run(drain(w,'p',execute));execute.assert_not_called();self.assertEqual(w.db.execute('SELECT state FROM agent_plan_actions').fetchone()[0],'结果待核对')
 @boundary('EX04','任务控制','取消任务p后恢复扫描','取消任务不执行，其他任务不受影响',['被取消任务恢复执行'])
 def test_cancelled_plan_not_dispatched(self):
  from durable_plan import drain,manage
  w=self.plan([{'工具':'状态查询'}]);manage(w.db,'u','p','取消');execute=AsyncMock();asyncio.run(drain(w,'p',execute));execute.assert_not_called()

 @boundary('IN01','必填与字段','删除已给会议名称/时间/所有参会人','逐项拒绝清空必填并保留原版本',['必填被删除'])
 def test_required_fields_cannot_be_cleared(self):
  from multi_meetings import handle
  for field in ('会议名称','预期开会时间','必选参会人'):
   with self.subTest(field=field):
    db=self.database();w=N(db=db,roles={'u':['提报人']},extract=AsyncMock(return_value={'会议':[{'字段':{'会议名称':'测试会','预期开会时间':'2026-11-30 10:00','必选参会人':'测试参与人'}}]}))
    asyncio.run(handle(w,'u','new','新增测试会，下周一10点，测试参与人参会'));before=db.execute('SELECT payload FROM meeting_drafts_v2').fetchone()[0]
    w.extract=AsyncMock(return_value={'会议':[{'草稿编号':1,'字段':{field:''}}]});asyncio.run(handle(w,'u','clear','删除必填内容'));self.assertEqual(db.execute('SELECT payload FROM meeting_drafts_v2').fetchone()[0],before)
 @boundary('IN02','对象权限','使用他人的草稿编号补充会议','不修改他人对象，不新建替代对象',['跨人串写'])
 def test_foreign_draft_id_cannot_be_modified(self):
  from multi_meetings import handle,initialize
  db=self.database();initialize(db);original=json.dumps({'会议名称':'别人的会议'});db.execute("INSERT INTO meeting_drafts_v2(owner,payload,state,source) VALUES('other',?,'草稿','one')",(original,));db.commit()
  w=N(db=db,roles={'u':['提报人']},extract=AsyncMock(return_value={'会议':[{'草稿编号':1,'字段':{'会议名称':'偷改'}}]}));asyncio.run(handle(w,'u','attack','修改会议'));self.assertEqual(db.execute('SELECT payload FROM meeting_drafts_v2').fetchone()[0],original)
 @boundary('IN03','去重范围','相同名称但两个明确不同时间的新会议','不因同名而错误合并',['过度去重'])
 def test_same_title_distinct_times_are_not_identical(self):
  from multi_meetings import handle
  db=self.database();w=N(db=db,roles={'u':['提报人']})
  for i,time in enumerate(('2026-11-30 10:00','2026-12-01 11:00')):
   w.extract=AsyncMock(return_value={'会议':[{'字段':{'会议名称':'同名测试会','预期开会时间':time,'必选参会人':'测试参与人'}}]});asyncio.run(handle(w,'u',str(i),'新增同名测试会，时间'+time))
  self.assertEqual(db.execute('SELECT COUNT(*) FROM meeting_drafts_v2').fetchone()[0],2)
 @boundary('PB01','发布权限','普通联系人要求发布日程','在访问发送工具前拒绝',['越权群发'])
 def test_ordinary_user_cannot_release(self):
  from publication_bundle import release
  self.assertIn('最高管理员',release(N(),'ordinary','2026-11-30'))
 @boundary('PB02','审批依赖','只有管理员确认，未完成两级审核就发布','首次发布被阻止',['越过审批发布'])
 def test_missing_reviews_cannot_release(self):
  from publication_bundle import release
  db=self.database();db.execute('CREATE TABLE schedule_runs(week TEXT,revision TEXT)');db.execute("INSERT INTO schedule_runs VALUES('2026-11-30','r1')");db.commit()
  self.assertIn('首次发布需要',release(N(db=db),ADMIN,'2026-11-30'))
 @boundary('DC01','业务决策会','目标周没有任何议题','零议题仍询问整场负责人，不自动生成业务决策会',['零议题造会'])
 def test_zero_agenda_reports_owner_but_does_not_create_meeting(self):
  from decision_collection import tick
  db=self.database();db.execute('CREATE TABLE meeting_submissions(id INTEGER,sender TEXT,fields TEXT,kind TEXT,status TEXT)');asyncio.run(tick(N(db=db),N(),datetime(2026,11,27,21,tzinfo=TZ)))
  self.assertEqual(db.execute('SELECT COUNT(*) FROM decision_weekly_checks').fetchone()[0],1)
  job=db.execute('SELECT question,default_result,reference FROM approval_jobs').fetchone();self.assertIn('尚无事项提报',job[0]);self.assertTrue(json.loads(job[1])['未指定默认'])
  from decision_collection import materialize
  self.assertIn('未创建会议',materialize(db,json.loads(job[2])))
