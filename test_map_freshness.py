"""Generating maps reconciles actual inputs, not just presence of a prior PNG."""
import asyncio,json,sqlite3,unittest
from unittest.mock import patch,AsyncMock
from scheduling_graph import ADMIN
import test_planning_intake_flow as fixtures
import meeting_intake_control as control
import schedule_preview_flow as flow

WEEK='2026-11-30'
class MapFreshness(unittest.TestCase):
 def fixture(self):
  helper=fixtures.PlanningIntake();self.addCleanup(helper.doCleanups);w,calls,root=helper.fixture(True)
  helper.request(w,'生成本周会议地图');calls.clear();return w,calls,root
 def state(self,w):return json.loads(w.db.execute('SELECT payload FROM schedule_runs WHERE week=? ORDER BY rowid DESC LIMIT 1',(WEEK,)).fetchone()[0])
 def revision(self,w):return w.db.execute('SELECT revision FROM schedule_runs WHERE week=? ORDER BY rowid DESC LIMIT 1',(WEEK,)).fetchone()[0]
 def pending(self,w,number=2,week=WEEK,complete=True,status='待管理员核对'):
  p={'会议名称':'【示例城市】预算审核会','目标周':week,'预期开会时间':'2026-12-02 13:40—15:00','必选参会人':'示例成员006、审批人甲、示例成员017、负责人乙、示例成员015、郭凯' if complete else '', '负责人':'审批人乙','预计时长':'80分钟','会议地点':'待定','名称已核对':True}
  from meeting_lifecycle import prepare
  p=prepare(p,week,actor=ADMIN,source='fixture-confirmed-new-budget',confirmed=complete)
  w.db.execute("INSERT INTO meeting_submissions(id,sender,kind,fields,status) VALUES(?,'admin-source','会议提报',?,?)",(number,json.dumps(p),status));w.db.commit()
 def request(self,w,text='生成本周会议地图',mid='fresh'):
  from meeting_pending_router import handle
  return asyncio.run(handle(w,None,ADMIN,mid,text))

 def test_pending_meeting_is_admitted_and_appears_in_new_map(self):
  w,calls,_=self.fixture();old=self.revision(w);self.pending(w)
  answer=self.request(w);self.assertIn('已生成并发送图片',answer);self.assertNotEqual(self.revision(w),old)
  budget=next(r for r in self.state(w)['rows'] if r['title']=='【示例城市】预算审核会')
  self.assertEqual((budget['date'],budget['start'],budget['end']),('2026-12-02','13:40','15:00'))
  self.assertTrue(w.db.execute("SELECT 1 FROM meetings WHERE id='submission-2'").fetchone());self.assertEqual(sum(c['msg_type']=='image' for c in calls),1)
 def test_canonical_field_changes_refresh_without_magic_replan_words(self):
  w,_,_=self.fixture()
  for i,(field,value) in enumerate([('负责人','审批人乙'),('拟用地点','103'),('时长分钟',45),('备注','资料核验'),('固定时间','2026-11-30 11:00')]):
   old=self.revision(w);p=json.loads(w.db.execute("SELECT payload FROM meetings WHERE id='submission-1'").fetchone()[0]);p[field]=value
   w.db.execute("UPDATE meetings SET payload=? WHERE id='submission-1'",(json.dumps(p),));w.db.commit()
   self.request(w,'请给我生成本周会议地图','change'+str(i));self.assertNotEqual(self.revision(w),old)
   self.assertEqual(dict(self.state(w)['meetings'])['submission-1'][field],value)
 def test_bu_and_rule_changes_are_compared_to_snapshot(self):
  w,_,_=self.fixture();old=self.revision(w)
  w.db.execute('INSERT INTO bu_schedule_import VALUES(?,?,?,?,?)',(WEEK,'2026-12-02','新增BU会','16:00','17:00'));w.db.commit()
  self.request(w);self.assertNotEqual(self.revision(w),old);self.assertEqual(len(self.state(w)['blocks']),2)
  old=self.revision(w);rules=json.loads(w.db.execute('SELECT payload FROM schedule_week_rules').fetchone()[0]);rules['上午结束']='11:50'
  w.db.execute('UPDATE schedule_week_rules SET payload=?',(json.dumps(rules),));w.db.commit();self.request(w,mid='rules')
  self.assertNotEqual(self.revision(w),old);self.assertEqual(self.state(w)['rules']['上午结束'],'11:50')
 def test_linked_agenda_changes_are_in_actual_planner_input(self):
  w,_,_=self.fixture();w.db.execute('CREATE TABLE meeting_agenda_links(meeting TEXT,submission INTEGER)')
  w.db.execute("INSERT INTO meeting_submissions(id,sender,kind,fields,status) VALUES(3,'reporter','业务决策会议事项提报',?,'待核对')",(json.dumps({'目标周':WEEK,'业务决策会议事项提报':'新增有效议题'}),));w.db.execute("INSERT INTO meeting_agenda_links VALUES('submission-1',3)");w.db.commit()
  old=self.revision(w);self.request(w);self.assertNotEqual(self.revision(w),old);self.assertEqual(dict(self.state(w)['meetings'])['submission-1']['议题'],['新增有效议题'])
 def test_unchanged_inputs_send_existing_without_recalculating(self):
  w,calls,_=self.fixture();old=self.revision(w)
  with patch.object(w.scheduling,'run',wraps=w.scheduling.run) as run:answer=self.request(w);run.assert_not_called()
  self.assertIn('未发现需重新排期的变化',answer);self.assertIn('现有会议日程图已发送',answer);self.assertEqual(self.revision(w),old)
 def test_incomplete_and_late_records_do_not_get_silently_admitted(self):
  w,_,_=self.fixture();self.pending(w,complete=False);self.pending(w,3,status='迟报待最高管理员核对')
  old=self.revision(w);answer=self.request(w);self.assertEqual(self.revision(w),old)
  self.assertIn('必选参会人',answer);self.assertFalse(w.db.execute("SELECT 1 FROM meetings WHERE id IN ('submission-2','submission-3')").fetchone())
 def test_explicit_existing_only_does_not_admit_new_data(self):
  w,_,_=self.fixture();old=self.revision(w);self.pending(w)
  answer=asyncio.run(control.request_schedule(w,ADMIN,'existing-only','不要更新，只发已有会议地图',WEEK,view_only=True));self.assertEqual(self.revision(w),old);self.assertIn('现有会议日程图',answer)
  self.assertFalse(w.db.execute("SELECT 1 FROM meetings WHERE id='submission-2'").fetchone())
 def test_only_send_to_me_is_not_permission_to_ignore_new_inputs(self):
  w,_,_=self.fixture();old=self.revision(w);self.pending(w)
  self.request(w,'生成本周会议地图，只发给我');self.assertNotEqual(self.revision(w),old)
 def test_non_replan_model_output_still_updates_actual_new_inputs(self):
  from meeting_pending_router import dispatch_intent
  w,_,_=self.fixture();self.pending(w)
  answer=asyncio.run(dispatch_intent(w,None,ADMIN,'model-context','管理员同意将预算审核会加入本周日程',{'意图':'排期请求','目标周':WEEK,'重新排布':False,'地图模式':'仅发送已有图','上下文有新增修改':False}))
  self.assertIn('已生成并发送图片',answer);self.assertEqual(len(self.state(w)['rows']),2)
 def test_unknown_and_paused_flow_does_not_repeat_or_admit(self):
  for state in ('已暂停','图片发送待核对'):
   w,calls,_=self.fixture();self.pending(w);w.db.execute('UPDATE preview_flows SET state=?,result=?',(state,'请先核查原任务'));w.db.commit()
   before=len(calls);answer=self.request(w);self.assertIn('请先核查',answer);self.assertEqual(len(calls),before)
   self.assertFalse(w.db.execute("SELECT 1 FROM meetings WHERE id='submission-2'").fetchone())
 def test_same_message_does_not_reapply_and_new_message_reuses_new_map(self):
  w,calls,_=self.fixture();self.pending(w);first=self.request(w);before=len(calls);new=self.revision(w)
  self.assertEqual(self.request(w),first);self.assertEqual(len(calls),before)
  self.request(w,mid='new-request');self.assertEqual(self.revision(w),new);self.assertEqual(w.db.execute("SELECT count(*) FROM meetings WHERE id='submission-2'").fetchone()[0],1)
 def test_other_target_week_does_not_force_current_week_regeneration(self):
  w,_,_=self.fixture();self.pending(w,week='2026-12-07');old=self.revision(w)
  with patch.object(w.scheduling,'run',wraps=w.scheduling.run) as run:self.request(w);run.assert_not_called()
  self.assertEqual(self.revision(w),old)
 def test_new_revision_retires_old_preview_question_and_does_not_inherit_confirmation(self):
  w,_,_=self.fixture();old=self.revision(w)
  w.db.execute('CREATE TABLE schedule_admin_confirmations(week TEXT,revision TEXT,userid TEXT,source TEXT,PRIMARY KEY(week,revision))');w.db.execute('INSERT INTO schedule_admin_confirmations VALUES(?,?,?,?)',(WEEK,old,ADMIN,'old-authority'));w.db.commit();self.pending(w)
  self.request(w);new=self.revision(w);self.assertNotEqual(new,old)
  self.assertFalse(w.db.execute('SELECT 1 FROM schedule_admin_confirmations WHERE week=? AND revision=?',(WEEK,new)).fetchone())
  active=[json.loads(raw)['revision'] for raw, in w.db.execute("SELECT reference FROM approval_jobs WHERE state IN ('待回复','待发送','待补充')")]
  self.assertEqual(active,[new])
 def test_refresh_reuses_still_valid_explicit_no_bu(self):
  helper=fixtures.PlanningIntake();self.addCleanup(helper.doCleanups);w,calls,_=helper.fixture(True)
  w.db.execute('DELETE FROM bu_schedule_import');w.db.execute('DELETE FROM schedule_week_rules');w.db.commit();helper.request(w,'排本周会议')
  w.extract=AsyncMock(return_value={'决定':'本周无BU','目标周':WEEK,'剩余请求':''});asyncio.run(flow.reply(w,ADMIN,'none','本周没有BU'))
  before=len(calls);self.pending(w);answer=self.request(w)
  self.assertIn('已生成并发送图片',answer);self.assertEqual(len(calls)-before,2);self.assertEqual(self.state(w)['blocks'],[])
 def test_mixed_modify_then_generate_does_not_refresh_a_second_time(self):
  from durable_plan import run_plan
  from preview_revision import refresh
  w,calls,_=self.fixture();audit=sqlite3.connect(':memory:');self.addCleanup(audit.close)
  actions=[{'动作编号':'1','工具':'修改会议','会议编号':'submission-1','目标周':WEEK,'变更':{'负责人':'审批人乙'},'请求':'测试经营会负责人改为审批人乙'},{'动作编号':'2','依赖':['1'],'工具':'生成日程图','目标周':WEEK,'请求':'生成本周会议地图'}]
  answer=asyncio.run(run_plan(w,audit,ADMIN,'mixed','负责人改为审批人乙，然后生成会议地图',actions,{'目标周':WEEK},None))
  self.assertIn('已更新负责人',answer);self.assertEqual(asyncio.run(refresh(w,ADMIN,'mixed')),'');self.assertEqual(asyncio.run(refresh(w,ADMIN,'mixed')),'')
  self.assertEqual(sum(c['msg_type']=='image' for c in calls),1);self.assertEqual(dict(self.state(w)['meetings'])['submission-1']['负责人'],'审批人乙')
  self.assertEqual([s for s, in w.db.execute('SELECT state FROM agent_plan_actions ORDER BY ordinal')],['已完成','已完成'])
 def test_new_confirmed_bu_supersedes_previous_no_bu_basis(self):
  helper=fixtures.PlanningIntake();self.addCleanup(helper.doCleanups);w,calls,_=helper.fixture(True)
  w.db.execute('DELETE FROM bu_schedule_import');w.db.execute('DELETE FROM schedule_week_rules');w.db.commit();helper.request(w,'排本周会议')
  w.extract=AsyncMock(return_value={'决定':'本周无BU','目标周':WEEK,'剩余请求':''});asyncio.run(flow.reply(w,ADMIN,'none','本周没有BU'))
  w.db.execute('INSERT INTO bu_schedule_import VALUES(?,?,?,?,?)',(WEEK,'2026-12-04','新确认BU','09:00','10:00'))
  w.db.execute('UPDATE schedule_week_rules SET payload=?',(json.dumps({'BU已核对':True,'忽略BU':False}),));w.db.commit()
  self.request(w);self.assertEqual(len(self.state(w)['blocks']),1);self.assertEqual(w.db.execute('SELECT bu_state FROM preview_flows').fetchone()[0],'本周BU已确认')
 def test_already_matching_edit_allows_dependent_generation(self):
  from durable_plan import run_plan
  w,_,_=self.fixture();audit=sqlite3.connect(':memory:');self.addCleanup(audit.close)
  current=dict(self.state(w)['meetings'])['submission-1']['负责人']
  actions=[{'动作编号':'1','工具':'修改会议','会议编号':'submission-1','目标周':WEEK,'变更':{'负责人':current},'请求':'负责人登记为'+str(current)},{'动作编号':'2','依赖':['1'],'工具':'生成日程图','目标周':WEEK,'请求':'生成本周会议地图'}]
  answer=asyncio.run(run_plan(w,audit,ADMIN,'same-value','登记负责人后生成会议地图',actions,{'目标周':WEEK},None))
  self.assertIn('与当前记录一致',answer);self.assertIn('现有会议日程图',answer);self.assertEqual([s for s, in w.db.execute('SELECT state FROM agent_plan_actions ORDER BY ordinal')],['已完成','已完成'])
