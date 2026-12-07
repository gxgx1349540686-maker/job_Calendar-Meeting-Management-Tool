import asyncio,json,sqlite3,unittest
from unittest.mock import AsyncMock,patch
from types import SimpleNamespace as N
from datetime import datetime
from meeting_policy import TZ
from scheduling_graph import ADMIN,Scheduling
import meeting_intake_control as control
import schedule_preview_flow as flow
import test_preview_flow as fixtures

WEEK='2026-11-30'


class PlanningIntake(unittest.TestCase):
    def fixture(self,checked=True):
        helper=fixtures.PreviewFlow();self.addCleanup(helper.doCleanups)
        w,calls,root=helper.fixture()
        w.extract=AsyncMock(side_effect=AssertionError('No real or substituted model decision needed for explicit schedule requests'))
        w.db.executescript('CREATE TABLE schedule_week_rules(week TEXT PRIMARY KEY,payload TEXT);CREATE TABLE bu_schedule_import(week_start TEXT,meeting_date TEXT,title TEXT,starts TEXT,ends TEXT);')
        rules={'BU已核对':True,'可排时段':[{'开始':'09:00','结束':'12:00'},{'开始':'13:40','结束':'18:00'}]}
        w.db.execute('INSERT INTO schedule_week_rules VALUES(?,?)',(WEEK,json.dumps(rules)))
        w.db.execute('INSERT INTO bu_schedule_import VALUES(?,?,?,?,?)',(WEEK,'2026-12-04','BU例会','09:00','10:00'))
        p=json.loads(w.db.execute('SELECT fields FROM meeting_submissions').fetchone()[0]);p['名称已核对']=checked
        if not checked:p.pop('资料核对',None);p['会议阶段']='待核对'
        w.db.execute('UPDATE meeting_submissions SET fields=?',(json.dumps(p),));w.db.commit()
        return w,calls,root

    def request(self,w,text,mid='request'):
        from meeting_pending_router import handle
        return asyncio.run(handle(w,None,ADMIN,mid,text))

    def test_three_requested_phrasings_start_real_preview_not_clarification(self):
        for i,text in enumerate(['生成本周会议地图','排本周会议日程','排本周会议']):
            w,calls,root=self.fixture()
            answer=self.request(w,text,str(i));self.assertIn('已生成并发送图片',answer)
            self.assertEqual(w.db.execute('SELECT count(*) FROM preview_flows WHERE week=?',(WEEK,)).fetchone()[0],1)
            self.assertTrue(list((root/'outputs').glob('*.png')));w.extract.assert_not_awaited()

    def test_existing_schedule_sends_without_running_scheduler_again(self):
        w,calls,_=self.fixture();self.request(w,'排本周会议')
        with patch.object(w.scheduling,'run',wraps=w.scheduling.run) as run:
            answer=self.request(w,'生成本周会议地图','second');run.assert_not_called()
        self.assertIn('现有会议日程图已发送',answer);self.assertEqual(sum(p['msg_type']=='image' for p in calls),2)

    def test_explicit_replan_runs_scheduler_and_new_generation(self):
        w,calls,_=self.fixture();self.request(w,'排本周会议')
        with patch.object(w.scheduling,'run',wraps=w.scheduling.run) as run:
            self.request(w,'重新排布本周会议','replan');self.assertEqual(run.call_count,1)
        self.assertEqual(w.db.execute('SELECT generation FROM preview_flows').fetchone()[0],2)

    def test_unconfirmed_material_waits_then_admin_confirmation_enters_schedule(self):
        w,calls,root=self.fixture(False);answer=self.request(w,'生成本周会议地图')
        self.assertIn('以下提报仍需核对',answer)
        self.assertEqual(w.db.execute('SELECT state FROM preview_flows').fetchone()[0],'资料待补')
        self.assertFalse(list((root/'outputs').glob('*.png')))
        answer=self.request(w,'测试经营会资料确认','confirm-material')
        self.assertIn('已生成并发送图片',answer)
        self.assertEqual(w.db.execute('SELECT status FROM meeting_submissions').fetchone()[0],'待安排')
        self.assertFalse(flow.exists(w.db,'published_versions'));self.assertFalse(flow.exists(w.db,'native_calendar_links'))

    def test_two_does_not_confirm_three_pending_names(self):
        w,_,_=self.fixture(False)
        for i in (2,3):
            p={'会议名称':'待核会议'+str(i),'目标周':WEEK,'预期开会时间':WEEK+' 14:00','必选参会人':'甲','名称已核对':False}
            w.db.execute("INSERT INTO meeting_submissions(id,sender,kind,fields,status) VALUES(?,'owner','会议提报',?,'待管理员核对')",(i,json.dumps(p)))
        w.db.commit();control.prompt(w.db,ADMIN,WEEK,'shown')
        answer=self.request(w,'两个会议确认','two');self.assertIn('请写出本次确认的2场名称',answer)
        self.assertFalse(any(json.loads(r[0]).get('名称已核对') for r in w.db.execute('SELECT fields FROM meeting_submissions')))

    def test_named_partial_confirmation_does_not_confirm_other_names(self):
        w,_,_=self.fixture(False);p={'会议名称':'另一会议','目标周':WEEK,'预期开会时间':WEEK+' 14:00','必选参会人':'甲','名称已核对':False}
        w.db.execute("INSERT INTO meeting_submissions(id,sender,kind,fields,status) VALUES(2,'owner','会议提报',?,'待管理员核对')",(json.dumps(p),));w.db.commit()
        control.prompt(w.db,ADMIN,WEEK,'shown')
        answer=self.request(w,'测试经营会名称确认','one')
        flags=[json.loads(r[0]).get('名称已核对') for r in w.db.execute('SELECT fields FROM meeting_submissions ORDER BY id')]
        self.assertEqual(flags,[True,False]);self.assertIn('另一会议',answer)

    def test_stale_confirmation_rejected_without_overwrite(self):
        w,_,_=self.fixture(False);control.prompt(w.db,ADMIN,WEEK,'shown')
        p=json.loads(w.db.execute('SELECT fields FROM meeting_submissions').fetchone()[0]);p['预期开会时间']=WEEK+' 11:00'
        w.db.execute('UPDATE meeting_submissions SET fields=?',(json.dumps(p),));w.db.commit()
        answer=self.request(w,'以上会议名称全部确认','stale');self.assertIn('已变化',answer)
        self.assertFalse(json.loads(w.db.execute('SELECT fields FROM meeting_submissions').fetchone()[0])['名称已核对'])

    def test_plain_confirmation_answers_current_batch_without_magic_words(self):
        w,_,_=self.fixture(False);p={'会议名称':'另一会议','目标周':WEEK,'预期开会时间':WEEK+' 14:00','必选参会人':'甲','名称已核对':False}
        w.db.execute("INSERT INTO meeting_submissions(id,sender,kind,fields,status) VALUES(2,'owner','会议提报',?,'待管理员核对')",(json.dumps(p),));w.db.commit()
        control.prompt(w.db,ADMIN,WEEK,'shown');answer=self.request(w,'确认','plain')
        self.assertTrue(all(json.loads(r[0]).get('名称已核对') for r in w.db.execute('SELECT fields FROM meeting_submissions')))
        self.assertIn('已保存管理员核对修订',answer)

    def test_old_intake_prompt_does_not_swallow_new_review_confirmation(self):
        w,_,_=self.fixture(False);control.prompt(w.db,ADMIN,WEEK,'old-intake')
        w.db.execute('CREATE TABLE review_message_drafts(state TEXT)');w.db.execute("INSERT INTO review_message_drafts VALUES('等待管理员确认正文')");w.db.commit()
        self.assertIsNone(asyncio.run(control.confirm_reply(w,ADMIN,'review-confirm','确认')))
        self.assertFalse(json.loads(w.db.execute('SELECT fields FROM meeting_submissions').fetchone()[0])['名称已核对'])

    def test_why_no_map_reads_actual_flow_instead_of_overlap_reply(self):
        w,_,_=self.fixture(False);answer=self.request(w,'本周11月30日待核对阶段会议未完成排会，为什么不生成会议地图？为什么不排')
        self.assertIn('名称全部确认',answer);self.assertNotIn('时间重叠',answer);w.extract.assert_not_awaited()

    def test_model_candidate_can_edit_pending_draft_and_submission_together(self):
        w,_,_=self.fixture(False)
        from multi_meetings import initialize
        from meeting_records import initialize as links
        initialize(w.db);links(w.db)
        raw=w.db.execute('SELECT fields FROM meeting_submissions').fetchone()[0]
        w.db.execute("INSERT INTO meeting_drafts_v2(id,owner,payload,state,source) VALUES(1,'owner',?,'待核对','source')",(raw,));w.db.execute('INSERT INTO meeting_draft_submission VALUES(1,1)');w.db.commit()
        item=control.catalog(w.db,WEEK)[0]
        action={'编号':item['编号'],'版本':item['版本'],'确认名称':True,'变更':{'预期开会时间':'2026-12-03下午','必选参会人':'甲、乙','会议地点':'103'}}
        answer=asyncio.run(control.apply_candidates(w,ADMIN,'edit','测试经营会改到周四下午，参会甲乙，地点103，名称确认',WEEK,[action]))
        draft=json.loads(w.db.execute('SELECT payload FROM meeting_drafts_v2').fetchone()[0]);sub=json.loads(w.db.execute('SELECT fields FROM meeting_submissions').fetchone()[0])
        self.assertEqual(draft,sub);self.assertEqual(sub['预期开会时间'],'2026-12-03下午');self.assertTrue(sub['名称已核对']);self.assertIn('已保存',answer)

    def test_filling_incomplete_draft_promotes_into_pending_submission(self):
        w,_,_=self.fixture();w.db.execute('DELETE FROM meeting_submissions')
        from multi_meetings import initialize
        from meeting_records import initialize as links
        initialize(w.db);links(w.db)
        w.db.execute("INSERT INTO meeting_drafts_v2(id,owner,payload,state,source) VALUES(1,'owner',?,'草稿','source')",(json.dumps({'会议名称':'草稿会议','目标周':WEEK}),));w.db.commit()
        item=control.catalog(w.db,WEEK)[0];a={'编号':item['编号'],'版本':item['版本'],'确认名称':True,'变更':{'预期开会时间':'2026-12-01下午','必选参会人':'甲'}}
        asyncio.run(control.apply_candidates(w,ADMIN,'complete','补到周二下午，参会甲，名称确认',WEEK,[a]))
        self.assertEqual(w.db.execute('SELECT state FROM meeting_drafts_v2').fetchone()[0],'待安排');self.assertEqual(w.db.execute('SELECT count(*) FROM meeting_submissions').fetchone()[0],1)

    def test_bad_approval_candidate_cannot_override_negative(self):
        w,_,_=self.fixture(False);item=control.catalog(w.db,WEEK)[0]
        answer=asyncio.run(control.apply_candidates(w,ADMIN,'no','不要确认名称',WEEK,[{'编号':item['编号'],'版本':item['版本'],'确认名称':True}]))
        self.assertIn('未将否定',answer);self.assertFalse(json.loads(w.db.execute('SELECT fields FROM meeting_submissions').fetchone()[0])['名称已核对'])

    def test_partial_positive_and_negative_are_scoped_to_complete_clauses(self):
        w,_,_=self.fixture(False)
        p={'会议名称':'另一会议','目标周':WEEK,'预期开会时间':WEEK+' 14:00','必选参会人':'甲','名称已核对':False}
        w.db.execute("INSERT INTO meeting_submissions(id,sender,kind,fields,status) VALUES(2,'owner','会议提报',?,'待管理员核对')",(json.dumps(p),));w.db.commit()
        items=control.catalog(w.db,WEEK)
        text='测试经营会名称没问题，另一会议先别确认'
        actions=[{**items[0],'确认名称':True,'原文片段':'测试经营会名称没问题'}, {**items[1],'确认名称':True,'原文片段':'另一会议先别确认'}]
        asyncio.run(control.apply_candidates(w,ADMIN,'mixed-negative',text,WEEK,actions))
        self.assertTrue(json.loads(w.db.execute('SELECT fields FROM meeting_submissions WHERE id=1').fetchone()[0])['名称已核对'])
        self.assertFalse(json.loads(w.db.execute('SELECT fields FROM meeting_submissions WHERE id=2').fetchone()[0])['名称已核对'])

    def test_model_cannot_trim_negative_word_from_scope_evidence(self):
        w,_,_=self.fixture(False);item=control.catalog(w.db,WEEK)[0]
        answer=asyncio.run(control.apply_candidates(w,ADMIN,'trimmed','不要确认测试经营会名称',WEEK,[{**item,'确认名称':True,'原文片段':'确认测试经营会名称'}]))
        self.assertIn('原文分句未能核实',answer)
        self.assertFalse(json.loads(w.db.execute('SELECT fields FROM meeting_submissions').fetchone()[0])['名称已核对'])

    def test_model_can_quote_multiple_complete_adjacent_clauses(self):
        w,_,_=self.fixture(False);item=control.catalog(w.db,WEEK)[0]
        text='测试经营会改到周四17:00，时长60分钟，地点103，参会人别动'
        answer=asyncio.run(control.apply_candidates(w,ADMIN,'full-quote',text,WEEK,[{**item,'确认名称':False,'原文片段':text,'变更':{'预期开会时间':'2026-12-03 17:00','预计时长':'60分钟','会议地点':'103'}}]))
        p=json.loads(w.db.execute('SELECT fields FROM meeting_submissions').fetchone()[0])
        self.assertEqual(p['预期开会时间'],'2026-12-03 17:00');self.assertEqual(p['会议地点'],'103');self.assertEqual(p['预计时长'],'60分钟');self.assertIn('已保存',answer)

    def test_nonadmin_cannot_apply_admin_edit(self):
        w,_,_=self.fixture(False);answer=asyncio.run(control.apply_candidates(w,'staff','unauthorized','全部确认',WEEK,[]))
        self.assertIn('管理员',answer);self.assertFalse(json.loads(w.db.execute('SELECT fields FROM meeting_submissions').fetchone()[0])['名称已核对'])

    def test_period_placeholder_is_planned_as_constraint_not_fixed_clock(self):
        w,_,_=self.fixture();p=json.loads(w.db.execute('SELECT fields FROM meeting_submissions').fetchone()[0]);p['预期开会时间']='2026-12-01下午'
        from meeting_lifecycle import prepare
        p=prepare(p,WEEK,actor=ADMIN,source='fixture-period-confirmed',confirmed=True)
        w.db.execute('UPDATE meeting_submissions SET fields=?',(json.dumps(p),));w.db.commit();answer=self.request(w,'排本周会议')
        state=json.loads(w.db.execute('SELECT payload FROM schedule_runs ORDER BY rowid DESC LIMIT 1').fetchone()[0]);row=state['rows'][0]
        self.assertEqual(row['date'],'2026-12-01');self.assertGreaterEqual(row['start'],'12:00');self.assertIn('已生成',answer)

    def test_known_no_bu_is_kept_when_missing_people_resumes_preview(self):
        w,calls,_=self.fixture(False)
        p=json.loads(w.db.execute('SELECT fields FROM meeting_submissions').fetchone()[0]);p['必选参会人']=''
        w.db.execute('UPDATE meeting_submissions SET fields=?',(json.dumps(p),))
        w.db.execute('DELETE FROM bu_schedule_import');w.db.execute('DELETE FROM schedule_week_rules');w.db.commit()
        self.request(w,'排本周会议')
        w.extract=AsyncMock(return_value={'决定':'本周无BU','目标周':WEEK,'剩余请求':''})
        asyncio.run(flow.reply(w,ADMIN,'no-bu','本周没有BU安排'));before=len(calls)
        self.assertEqual(w.db.execute('SELECT state FROM preview_flows').fetchone()[0],'资料待补')
        item=control.catalog(w.db,WEEK)[0]
        answer=asyncio.run(control.apply_candidates(w,ADMIN,'supply','测试经营会参会人补为甲',WEEK,[{**item,'变更':{'必选参会人':'甲'}}]))
        self.assertIn('已生成并发送图片',answer)
        self.assertEqual(w.db.execute('SELECT bu_state FROM preview_flows').fetchone()[0],'管理员确认无BU')
        self.assertEqual(len(calls)-before,2)

    def test_zero_agenda_decision_is_excluded_without_blocking_ordinary(self):
        w,_,_=self.fixture();p={'会议名称':'业务决策会','目标周':WEEK,'预期开会时间':WEEK+' 14:00','必选参会人':'甲','名称已核对':True}
        w.db.execute("INSERT INTO meeting_submissions(id,sender,kind,fields,status) VALUES(2,'owner','会议提报',?,'待管理员核对')",(json.dumps(p),));w.db.commit()
        self.request(w,'排本周会议')
        names=[json.loads(r[0])['名称'] for r in w.db.execute('SELECT payload FROM meetings WHERE week=?',(WEEK,))]
        self.assertEqual(names,['测试经营会'])

    def test_generation_guard_does_not_swallow_other_business(self):
        for text in ['生成旅游地图','不要生成本周会议地图','排本周会议并查看运营事项','先把会议改到周四再排本周会议','如果可以就排本周会议']:
            self.assertFalse(control.schedule_request(text),text)
        self.assertFalse(control.replan_requested('不用重排，发送本周会议日程'))
        self.assertFalse(control.replan_requested('重新发送本周会议日程'))
        self.assertTrue(control.replan_requested('不用重排上周，请重新排布本周'))


class CurrentGeneration(unittest.TestCase):
    def test_a_b_a_gets_new_current_version_without_old_approval(self):
        db=sqlite3.connect(':memory:');self.addCleanup(db.close)
        db.executescript('CREATE TABLE schedule_runs(week TEXT,revision TEXT,payload TEXT,status TEXT,notice TEXT,PRIMARY KEY(week,revision));CREATE TABLE schedule_admin_confirmations(week TEXT,revision TEXT);')
        s=Scheduling.__new__(Scheduling)
        def state(title):return {'week':WEEK,'meetings':[],'blocks':[],'rows':[{'id':'m','title':title,'date':WEEK,'start':'14:00','end':'15:00','room':'103'}],'issues':[],'rules':{}}
        a=s.persist(db,state('A'))['revision'];db.execute('INSERT INTO schedule_admin_confirmations VALUES(?,?)',(WEEK,a));db.commit()
        b=s.persist(db,state('B'))['revision'];a2=s.persist(db,state('A'))['revision']
        self.assertNotEqual(a,a2);self.assertNotEqual(b,a2);self.assertEqual(db.execute('SELECT revision FROM schedule_runs ORDER BY rowid DESC LIMIT 1').fetchone()[0],a2)
        self.assertFalse(db.execute('SELECT 1 FROM schedule_admin_confirmations WHERE revision=?',(a2,)).fetchone())
        self.assertEqual(s.persist(db,state('A'))['revision'],a2)
