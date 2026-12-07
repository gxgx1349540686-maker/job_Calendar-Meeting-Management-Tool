"""Stage, scope, source projection and real PNG chain under the administrator policy."""
import asyncio,json,sqlite3,unittest
from unittest.mock import AsyncMock,patch
from scheduling_graph import ADMIN
from meeting_lifecycle import prepare,stage,signature,confirm,sync_sources
from meeting_route_scope import bu_display,ordinary_business
from planning_engine import plan
import test_planning_intake_flow as fixtures
WEEK='2026-11-30'

class Lifecycle(unittest.TestCase):
 def fixture(self):
  h=fixtures.PlanningIntake();self.addCleanup(h.doCleanups);return h.fixture(True)
 def source(self,**changes):return {'会议名称':'预算审核会','目标周':WEEK,'预期开会时间':'2026-12-02 13:40—15:00','必选参会人':'示例成员006、审批人乙','负责人':'审批人乙','预计时长':'80分钟','会议地点':'待定',**changes}
 def state(self,w):return json.loads(w.db.execute('SELECT payload FROM schedule_runs ORDER BY rowid DESC LIMIT 1').fetchone()[0])
 def map(self,w,mid='map'):
  from meeting_intake_control import request_schedule
  return asyncio.run(request_schedule(w,ADMIN,mid,'生成本周会议地图',WEEK))
 def pending(self,w):
  p=prepare(self.source(),WEEK);w.db.execute("INSERT INTO meeting_submissions(id,sender,kind,fields,status) VALUES(2,'source','会议提报',?,'待核对')",(json.dumps(p),));w.db.commit();return p
 def canonical(self):
  from meeting_fields import from_submission
  return from_submission(prepare(self.source(),WEEK,actor=ADMIN,source='approved',confirmed=True),'source',2,WEEK)
 def planning(self,p,blocks=None,rules=None,others=None):return plan({'week':WEEK,'meetings':[*(others or []),('m',p)],'blocks':blocks or [],'rules':rules or {}})

 def test_complete_intake_is_pending_until_material_confirmation(self):
  p=prepare(self.source(),WEEK);self.assertEqual(stage(p,WEEK),'待核对');self.assertNotIn('资料核对',p)
  p=prepare(p,WEEK,actor=ADMIN,source='confirmed',confirmed=True);self.assertEqual(stage(p,WEEK),'待安排')
 def test_name_confirmation_alone_does_not_confirm_all_material(self):
  w,_,_=self.fixture();self.pending(w)
  from meeting_intake_control import catalog,apply_candidates
  entry=next(r for r in catalog(w.db,WEEK) if r['名称']=='预算审核会')
  asyncio.run(apply_candidates(w,ADMIN,'name-only','预算审核会名称确认',WEEK,[{**entry,'确认名称':True,'变更':{}}]))
  p=json.loads(w.db.execute('SELECT fields FROM meeting_submissions WHERE id=2').fetchone()[0]);self.assertTrue(p['名称已核对']);self.assertEqual(stage(p,WEEK),'待核对')
 def test_incomplete_intake_stays_material_draft(self):
  p=prepare(self.source(必选参会人=''),WEEK,actor=ADMIN,source='confirmed',confirmed=True);self.assertEqual(stage(p,WEEK),'草稿')
 def test_old_confirmation_does_not_authorize_changed_fields(self):
  p=prepare(self.source(),WEEK,actor=ADMIN,source='confirmed',confirmed=True);p['会议地点']='103';self.assertEqual(stage(p,WEEK),'待核对')
 def test_source_and_canonical_have_same_confirmation_signature(self):
  p=prepare(self.source(),WEEK,actor=ADMIN,source='confirmed',confirmed=True)
  from meeting_fields import from_submission
  canonical=from_submission(p,'source',2,WEEK);self.assertEqual(signature(canonical,WEEK),signature(p,WEEK));self.assertEqual(canonical['状态'],'待安排')
 def test_default_material_approval_stays_distinct_from_schedule_approval(self):
  p=prepare(self.source(默认资料核对={'result':'通过'}),WEEK);self.assertEqual(stage(p,WEEK),'待安排');self.assertNotIn('已发布',p.values())
 def test_new_unconfirmed_meeting_does_not_enter_existing_map(self):
  w,_,_=self.fixture();self.map(w);self.pending(w);answer=self.map(w,'pending-map')
  self.assertNotIn('预算审核会',[r['title'] for r in self.state(w)['rows']]);self.assertIn('资料待管理员确认',answer)
 def test_confirm_new_meeting_updates_original_source_and_real_map(self):
  w,calls,root=self.fixture();self.map(w);self.pending(w);old=w.db.execute('SELECT count(*) FROM meeting_submissions').fetchone()[0]
  answer=asyncio.run(confirm(w,ADMIN,'confirm-budget',WEEK,['预算审核会']));self.assertIn('进入待安排',answer);self.assertIn('已生成并发送图片',answer)
  row=next(r for r in self.state(w)['rows'] if r['title']=='预算审核会');self.assertEqual((row['date'],row['start'],row['end']),('2026-12-02','13:40','15:00'))
  self.assertEqual(w.db.execute('SELECT status FROM meeting_submissions WHERE id=2').fetchone()[0],'待安排');self.assertEqual(w.db.execute('SELECT count(*) FROM meeting_submissions').fetchone()[0],old);self.assertTrue(list((root/'outputs').glob('*.png')))
 def test_remove_pending_status_is_material_confirmation_not_cancellation(self):
  w,_,_=self.fixture();self.map(w);self.pending(w);asyncio.run(confirm(w,ADMIN,'material',WEEK,['预算审核会']))
  w.extract=AsyncMock(return_value={'意图':'资料核对','目标周':WEEK,'会议名称':['预算审核会']})
  from meeting_pending_router import handle
  a=asyncio.run(handle(w,None,ADMIN,'remove-label','预算审核会 将状态待核对删除'))
  count=w.db.execute('SELECT count(*) FROM meetings').fetchone()[0];again=asyncio.run(handle(w,None,ADMIN,'remove-label','预算审核会 将状态待核对删除'))
  self.assertEqual(a,again);self.assertEqual(w.db.execute('SELECT count(*) FROM meetings').fetchone()[0],count);self.assertEqual(w.db.execute('SELECT status FROM meeting_submissions WHERE id=2').fetchone()[0],'待安排')
 def test_confirmation_refuses_published_week(self):
  w,_,_=self.fixture();self.map(w);w.db.execute('CREATE TABLE published_versions(week TEXT,revision TEXT)');w.db.execute('INSERT INTO published_versions VALUES(?,?)',(WEEK,'current'));w.db.commit()
  answer=asyncio.run(confirm(w,ADMIN,'not-override',WEEK,['测试经营会']));self.assertIn('发布后调整',answer)
 def test_non_admin_cannot_confirm_shared_material(self):
  w,_,_=self.fixture();self.pending(w);answer=asyncio.run(confirm(w,'member','no',WEEK,['预算审核会']));self.assertIn('未修改',answer);self.assertEqual(w.db.execute('SELECT status FROM meeting_submissions WHERE id=2').fetchone()[0],'待核对')
 def test_explicit_bu_requests_select_only_bu_scope(self):
  for text in ('生成BU会议排期','查看本周BU会议日程图','请给我BU会议地图'):
   self.assertTrue(bu_display(text))
   from meeting_intake_control import schedule_request
   self.assertFalse(schedule_request(text))
 def test_combined_map_including_bu_is_not_bu_only(self):
  for text in ('生成示例城市和BU的会议日程地图','生成会议地图，包含BU','生成本周会议地图','生成会议地图，BU也要','生成会议地图，不要BU','先生成BU会议排期，再生成会议地图'):self.assertFalse(bu_display(text))
 def test_bu_display_does_not_replan_or_write_business_meetings(self):
  w,calls,root=self.fixture();self.map(w);before=w.db.execute('SELECT payload FROM meetings').fetchall();before_runs=w.db.execute('SELECT count(*) FROM schedule_runs').fetchone()[0]
  from meeting_pending_router import handle
  result=asyncio.run(handle(w,None,ADMIN,'only-bu','生成BU会议排期'));self.assertIn('仅展示BU',result);self.assertEqual(w.db.execute('SELECT payload FROM meetings').fetchall(),before);self.assertEqual(w.db.execute('SELECT count(*) FROM schedule_runs').fetchone()[0],before_runs);self.assertTrue(list((root/'outputs').glob('BU会议排期*.png')))
 def test_named_ordinary_meeting_never_uses_bu_material_model(self):
  w,_,_=self.fixture();self.map(w);w.extract=AsyncMock(side_effect=AssertionError('BU must not classify this request'))
  from bu_materials import handle
  self.assertIsNone(asyncio.run(handle(w,ADMIN,'ordinary','测试经营会 待核对删除')));w.extract.assert_not_awaited()
 def test_resolved_business_request_does_not_get_captured_by_bu(self):
  w,_,_=self.fixture();w.db.execute('CREATE TABLE meeting_interaction_trace(mid TEXT,userid TEXT,version TEXT,phase TEXT,detail TEXT)');w.db.execute('INSERT INTO meeting_interaction_trace VALUES(?,?,?,?,?)',('m',ADMIN,'v','意图候选',json.dumps({'意图':'业务请求'})));w.db.commit();self.assertTrue(ordinary_business(w.db,ADMIN,'m','这个待核对删除'));self.assertFalse(ordinary_business(w.db,ADMIN,'m','查看BU安排'))
 def test_planner_searches_authorized_window_instead_of_asking_immediately(self):
  p=self.canonical();p.pop('固定时间');p['偏好时间']='下午';p['排会约束']={'允许日期':['2026-12-02']};p=prepare(p,WEEK,actor=ADMIN,source='flex',confirmed=True)
  r=self.planning(p,[('2026-12-02','BU业务决策会','13:40','15:00')]);self.assertEqual(r['rows'][0]['start'],'15:00');self.assertTrue(r['planning_notes']);self.assertFalse(r['issues'])
 def test_explicit_auto_adjustment_can_move_conflicting_fixed_time(self):
  p=self.canonical();p['排会约束']={'允许日期':['2026-12-02'],'允许自动调整时间':True};p=prepare(p,WEEK,actor=ADMIN,source='auto-authorized',confirmed=True)
  r=self.planning(p,[('2026-12-02','BU业务决策会','13:40','15:00')]);self.assertEqual(r['rows'][0]['start'],'15:00');self.assertTrue(any('自动调整授权' in x for x in r['planning_notes']))
 def test_fixed_time_without_authorization_is_not_silently_moved(self):
  r=self.planning(self.canonical(),[('2026-12-02','BU业务决策会','13:40','15:00')]);self.assertEqual(r['rows'][0]['start'],'13:40');self.assertTrue(r['issues']);self.assertTrue(r['alternatives'])
 def test_verified_disjoint_bu_attendance_explains_parallel_schedule(self):
  r=self.planning(self.canonical(),[('2026-12-02','BU例会','13:40','15:00')],{'BU参会范围':{'2026-12-02 BU例会':{'已核实':True,'参会人':['其他人员']}}})
  self.assertFalse(r['issues']);self.assertTrue(any('无共同必到人员' in x for x in r['planning_notes']))
 def test_unknown_bu_attendance_never_counts_as_verified_no_conflict(self):
  r=self.planning(self.canonical(),[('2026-12-02','BU例会','13:40','15:00')]);self.assertTrue(r['issues']);self.assertFalse(any('无共同必到人员' in x for x in r['planning_notes']))
 def test_missing_dependency_does_not_hide_accepted_meeting(self):
  p=self.canonical();p['排会约束']={'排在之后':'不存在的会议'};p=prepare(p,WEEK,actor=ADMIN,source='dependency',confirmed=True);r=self.planning(p)
  self.assertFalse(r['rows']);self.assertEqual(r['unplaced'][0]['title'],'预算审核会');self.assertIn('已检查',r['unplaced'][0]['reason'])
 def test_unplaced_accepted_meeting_stays_visible_in_shared_schedule_query(self):
  w,_,_=self.fixture();self.map(w);state=self.state(w);p=self.canonical();state['meetings'].append(['extra',p]);state['unplaced']=[{'id':'extra','title':'预算审核会','reason':'已搜索可排范围，等待核实先后关系'}]
  w.db.execute('UPDATE schedule_runs SET payload=?',(json.dumps(state),));w.db.commit()
  from agent_gateway import read_meetings
  result=read_meetings(w.db,ADMIN,WEEK);record=next(r for r in result['会议'] if r['名称']=='预算审核会');self.assertEqual(record['阶段'],'待安排');self.assertIn('已搜索',record['排期处理说明'])
 def test_dependency_alias_is_resolved_before_escalation(self):
  p=self.canonical();p['排会约束']={'排在之后':'业务决策会'};p=prepare(p,WEEK,actor=ADMIN,source='dependency',confirmed=True)
  other={'名称':'示例城市大区业务决策会','状态':'待安排','固定时间':'2026-12-02 10:00','必须参会人':'审批人乙','时长分钟':60}
  r=self.planning(p,others=[('business',other)]);self.assertEqual(len(r['rows']),2);self.assertFalse(any('未定位' in x for x in r['issues']))
 def test_source_projection_updates_all_current_fields_and_stage(self):
  w,_,_=self.fixture();self.pending(w);p=self.canonical();p.update(负责人='示例成员017',拟用地点='103',固定时间='2026-12-03 14:00');p=prepare(p,WEEK,actor=ADMIN,source='changed',confirmed=True)
  with w.db:sync_sources(w.db,'submission-2',p,'changed')
  raw,status=w.db.execute('SELECT fields,status FROM meeting_submissions WHERE id=2').fetchone();f=json.loads(raw);self.assertEqual((f['负责人'],f['会议地点'],f['预期开会时间'],status),('示例成员017','103','2026-12-03 14:00','待安排'))
 def test_same_week_agenda_links_once_and_keeps_reporter_source(self):
  w,_,_=self.fixture();self.map(w);p=json.loads(w.db.execute('SELECT payload FROM meetings').fetchone()[0]);p['名称']='业务决策会';w.db.execute('UPDATE meetings SET payload=?',(json.dumps(p),));w.db.execute("INSERT INTO meeting_submissions(id,sender,kind,fields,status) VALUES(2,'real-reporter','业务决策会议事项提报',?,'待核对')",(json.dumps({'目标周':WEEK,'业务决策会议事项提报':'事项一'}),));w.db.commit()
  from meeting_agenda_sync import link
  link(w.db,WEEK);link(w.db,WEEK);self.assertEqual(w.db.execute('SELECT count(*) FROM meeting_agenda_links').fetchone()[0],1);self.assertEqual(w.db.execute('SELECT sender FROM meeting_submissions WHERE id=2').fetchone()[0],'real-reporter')

 def test_real_intake_then_confirmation_modification_and_cancellation_chain(self):
  w,calls,root=self.fixture();self.map(w)
  from multi_meetings import handle as intake
  w.extract=AsyncMock(return_value={'会议':[{'字段':self.source()}]})
  answer=asyncio.run(intake(w,ADMIN,'new-budget','新增预算审核会，负责人审批人乙，周三13:40—15:00，参会人示例成员006、审批人乙，地点待定'))
  self.assertIn('待核对',answer);self.assertEqual(w.db.execute('SELECT status FROM meeting_submissions WHERE id=2').fetchone()[0],'待核对')
  asyncio.run(confirm(w,ADMIN,'confirm-new',WEEK,['预算审核会']))
  from agent_gateway import execute_action
  from preview_revision import refresh
  answer=asyncio.run(execute_action(w,ADMIN,'edit-source','预算审核会地点改为103',{'工具':'修改会议','会议编号':'submission-2','变更':{'拟用地点':'103'}},{'目标周':WEEK},None));self.assertIn('已更新拟用地点',''.join(answer))
  asyncio.run(refresh(w,ADMIN,'edit-source'));self.assertEqual(next(r['room'] for r in self.state(w)['rows'] if r['id']=='submission-2'),'103')
  self.assertEqual(json.loads(w.db.execute('SELECT fields FROM meeting_submissions WHERE id=2').fetchone()[0])['会议地点'],'103')
  answer=asyncio.run(execute_action(w,ADMIN,'cancel-source','删除预算审核会',{'工具':'取消会议','会议编号':'submission-2'},{'目标周':WEEK},None));self.assertTrue(answer)
  asyncio.run(refresh(w,ADMIN,'cancel-source'));self.assertFalse(any(r['id']=='submission-2' for r in self.state(w)['rows']));self.assertEqual(w.db.execute('SELECT status FROM meeting_submissions WHERE id=2').fetchone()[0],'已撤回')
  self.assertEqual(w.db.execute('SELECT count(*) FROM meeting_submissions').fetchone()[0],2)

 def test_generic_business_candidate_for_remove_pending_uses_actual_local_record(self):
  w,_,_=self.fixture();self.map(w);self.pending(w)
  w.extract=AsyncMock(return_value={'意图':'业务请求','目标周':WEEK,'会议名称':['预算审核会'],'操作':'澄清'})
  from meeting_pending_router import handle
  answer=asyncio.run(handle(w,None,ADMIN,'natural-material','预算审核会 将状态待核对删除'))
  self.assertIn('进入待安排',answer);self.assertTrue(any(r['title']=='预算审核会' for r in self.state(w)['rows']))
 def test_negative_material_confirmation_does_not_change_stage(self):
  w,_,_=self.fixture();self.pending(w);w.extract=AsyncMock(return_value={'意图':'资料核对','目标周':WEEK,'会议名称':['预算审核会']})
  from meeting_pending_router import handle
  asyncio.run(handle(w,None,ADMIN,'negative-stage','不要删除预算审核会待核对状态'))
  self.assertEqual(w.db.execute('SELECT status FROM meeting_submissions WHERE id=2').fetchone()[0],'待核对')
 def test_default_date_can_change_only_under_the_explicit_default_policy(self):
  p=self.canonical();p.pop('固定时间');p['偏好时间']='下午';p['排会约束']={'允许日期':['2026-12-02'],'意向日期':'2026-12-02','默认日期可调整':True};p=prepare(p,WEEK,actor=ADMIN,source='default-day',confirmed=True)
  r=self.planning(p,[('2026-12-02','BU业务决策会','12:00','23:59')]);self.assertNotEqual(r['rows'][0]['date'],'2026-12-02');self.assertTrue(any('默认意向日期' in x for x in r['planning_notes']))
 def test_default_material_approval_is_invalid_after_an_unapproved_change(self):
  p=prepare(self.source(默认资料核对={'result':'通过'}),WEEK);p['必选参会人']='另一位';self.assertEqual(stage(p,WEEK),'待核对')
 def test_resolved_local_domain_is_not_reclassified_by_old_auxiliary_tasks(self):
  w,_,_=self.fixture();w.db.execute('CREATE TABLE meeting_interaction_trace(mid TEXT,userid TEXT,version TEXT,phase TEXT,detail TEXT)')
  from meeting_route_scope import local_handoff
  for domain,expected in [('示例城市会议',True),('BU',False),('运营事项',False)]:
   w.db.execute('INSERT INTO meeting_interaction_trace VALUES(?,?,?,?,?)',(domain,ADMIN,'v','意图候选',json.dumps({'意图':'业务请求','业务领域':domain,'会议名称':['新会议']})));w.db.commit();self.assertEqual(local_handoff(w.db,ADMIN,domain),expected)
 def test_post_publication_trial_does_not_confirm_material_until_admin_approval(self):
  w,_,_=self.fixture();self.map(w);rev=w.db.execute('SELECT revision FROM schedule_runs ORDER BY rowid DESC LIMIT 1').fetchone()[0]
  w.db.execute('CREATE TABLE published_versions(week TEXT PRIMARY KEY,revision TEXT)');w.db.execute('INSERT INTO published_versions VALUES(?,?)',(WEEK,rev));w.db.commit()
  from action_review import initialize
  initialize(w.db)
  from post_publication import propose,proposed_state,apply
  before=w.db.execute('SELECT payload FROM meetings').fetchone()[0]
  propose(w,'actual-requester','submission-1',WEEK,{'拟用地点':'105'},mid='request-post',raw='地点调整为105')
  number=w.db.execute("SELECT id FROM action_reviews WHERE kind='发布后调整' ORDER BY id DESC LIMIT 1").fetchone()[0]
  _,preview=proposed_state(w,number);self.assertEqual(preview['rows'][0]['room'],'105');self.assertEqual(w.db.execute('SELECT payload FROM meetings').fetchone()[0],before)
  with patch('post_publication.complete_publication',return_value='group step isolated'):asyncio.run(apply(w,ADMIN,number))
  after=json.loads(w.db.execute('SELECT payload FROM meetings').fetchone()[0]);self.assertEqual(stage(after,WEEK),'待安排');self.assertEqual(after['拟用地点'],'105')

if __name__=='__main__':unittest.main()
