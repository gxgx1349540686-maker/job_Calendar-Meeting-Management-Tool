import asyncio,json,sqlite3,unittest
from datetime import datetime
from types import SimpleNamespace as N
from unittest.mock import AsyncMock,patch
from meeting_policy import TZ
from collection_defaults import defaults,prefill_fields,record
from collection_prefill import save
from decision_collection import materialize


class Prefill(unittest.TestCase):
    def fixture(self,changes=None):
        timer=patch('collection_prefill.datetime');clock=timer.start();self.addCleanup(timer.stop)
        clock.now.return_value=datetime(2026,11,27,14,tzinfo=TZ)
        db=sqlite3.connect(':memory:');self.addCleanup(db.close)
        from meeting_intake import initialize
        initialize(db);db.execute('CREATE TABLE meetings(id TEXT,week TEXT,owner TEXT,payload TEXT)')
        audit=sqlite3.connect(':memory:');self.addCleanup(audit.close)
        audit.execute('CREATE TABLE incoming_audit(message_id TEXT,received_at TEXT)')
        audit.executemany('INSERT INTO incoming_audit VALUES(?,?)',[(mid,'2026-11-27T14:00:00+08:00') for mid in ('m','again','third')])
        return N(db=db,audit_db=audit,extract=AsyncMock(return_value={'变更':changes or {}}))

    def ref(self,topic='中台运营会'):return {'week':'2026-11-30','topic':topic,'collection_actor':'real-respondent','actual_question':'请确认是否安排'+topic}
    def fields(self,w):return [json.loads(row[0]) for row in w.db.execute("SELECT fields FROM meeting_submissions WHERE kind='会议提报'")]

    def test_operator_explicit_thursday_inherits_morning_sixty_and_verified_people(self):
        w=self.fixture();answer=asyncio.run(record(w,self.ref(),'通过','需要开会','m'));p=self.fields(w)[0]
        self.assertEqual(p['预期开会时间'],'2026-12-03上午');self.assertEqual(p['预计时长'],'60分钟')
        self.assertIn('审批人乙',p['必选参会人']);self.assertIn('示例成员014',p['必选参会人'])
        self.assertEqual(p['负责人'],'审批人乙');self.assertEqual(p['会议地点'],'待确认')
        self.assertEqual(w.db.execute('SELECT status FROM meeting_submissions').fetchone()[0],'待安排');self.assertFalse(w.db.execute("SELECT 1 FROM sqlite_master WHERE name='schedule_admin_confirmations'").fetchone())
        self.assertEqual(w.db.execute('SELECT count(*) FROM meetings').fetchone()[0],1)

    def test_collection_tuesday_afternoon_does_not_become_fifteen(self):
        w=self.fixture();asyncio.run(record(w,self.ref('收缴会'),'通过','需要开会','m'));p=self.fields(w)[0]
        self.assertEqual(p['预期开会时间'],'2026-12-01下午');self.assertEqual(p['预计时长'],'120分钟');self.assertNotIn('15:00',str(p));self.assertIn('各财务BP',p['必选参会人'])

    def test_explicit_day_only_preserves_period(self):
        w=self.fixture({'意向日期':'2026-12-04'});asyncio.run(record(w,self.ref('收缴会'),'通过','改到周五','m'))
        self.assertEqual(self.fields(w)[0]['预期开会时间'],'2026-12-04下午')

    def test_explicit_people_and_owner_are_used_without_changing_sender(self):
        w=self.fixture({'必选参会人':'原默认人员、王甲','负责人':'李乙'});asyncio.run(record(w,self.ref(),'修改','加王甲，负责人李乙','m'))
        p=self.fields(w)[0];self.assertEqual(p['负责人'],'李乙');self.assertEqual(p['必选参会人'],'原默认人员、王甲')
        self.assertEqual(w.db.execute('SELECT sender FROM meeting_submissions').fetchone()[0],'real-respondent')

    def test_no_meeting_on_explicit_no_or_zero_agenda(self):
        w=self.fixture();asyncio.run(record(w,self.ref('人事会'),'拒绝','不开','m'));self.assertEqual(self.fields(w),[])
        answer=materialize(w.db,{'week':'2026-11-30','agenda':[]});self.assertIn('未创建',answer);self.assertEqual(self.fields(w),[])
        w.extract.assert_not_awaited()

    def test_repeated_yes_reuses_submission_draft_and_content_version(self):
        w=self.fixture()
        for mid in ('m','again','third'):asyncio.run(record(w,self.ref(),'通过','需要开会',mid))
        self.assertEqual(len(self.fields(w)),1);self.assertEqual(w.db.execute('SELECT count(*) FROM meeting_drafts_v2').fetchone()[0],1)
        self.assertEqual(w.db.execute('SELECT version FROM collection_prefill_links').fetchone()[0],1)
        self.assertEqual(w.db.execute('SELECT count(*) FROM collection_prefill_inputs').fetchone()[0],3)

    def test_late_first_materialization_needs_highest_admin_reception(self):
        w=self.fixture();p=prefill_fields(defaults('收缴会','2026-11-30'))
        save(w.db,'real','收缴会',p,'late',current=datetime(2026,11,28,12,tzinfo=TZ))
        self.assertEqual(w.db.execute('SELECT status FROM meeting_submissions').fetchone()[0],'迟报待最高管理员核对');self.assertEqual(w.db.execute('SELECT count(*) FROM meetings').fetchone()[0],0)

    def test_same_name_different_content_is_not_merged(self):
        w=self.fixture();p=prefill_fields(defaults('收缴会','2026-11-30'));old={**p,'预期开会时间':'2026-12-04 10:00'};old.pop('收集主题')
        w.db.execute("INSERT INTO meeting_submissions(sender,kind,fields,status) VALUES('real','会议提报',?,'待管理员核对')",(json.dumps(old),));w.db.commit()
        answer=save(w.db,'real','收缴会',p,'new',current=datetime(2026,11,27,14,tzinfo=TZ))
        self.assertIn('须核实关联',answer);self.assertEqual(self.fields(w),[old])

    def test_linked_draft_is_filled_without_second_draft(self):
        w=self.fixture();from multi_meetings import initialize
        initialize(w.db);p=prefill_fields(defaults('中台运营会','2026-11-30'))
        w.db.execute("INSERT INTO meeting_drafts_v2(owner,payload,state,source) VALUES('real',?,'草稿','old')",(json.dumps({'会议名称':'中台运营会','目标周':'2026-11-30'}),));w.db.commit()
        save(w.db,'real','中台运营会',p,'new',current=datetime(2026,11,27,14,tzinfo=TZ));self.assertEqual(w.db.execute('SELECT count(*) FROM meeting_drafts_v2').fetchone()[0],1);self.assertEqual(len(self.fields(w)),1)

    def test_clock_period_conflict_does_not_create_invalid_submission(self):
        w=self.fixture({'具体开始时间':'09:00'});answer=asyncio.run(record(w,self.ref('收缴会'),'修改','九点','m'))
        self.assertIn('冲突',answer);self.assertEqual(self.fields(w),[])

    def test_same_name_different_draft_needs_relation_check(self):
        w=self.fixture();from multi_meetings import initialize
        initialize(w.db);old={'会议名称':'收缴会','目标周':'2026-11-30','预期开会时间':'2026-12-04 09:00'}
        w.db.execute("INSERT INTO meeting_drafts_v2(owner,payload,state,source) VALUES('real',?,'草稿','old')",(json.dumps(old),));w.db.commit()
        answer=save(w.db,'real','收缴会',prefill_fields(defaults('收缴会','2026-11-30')),'new')
        self.assertIn('须核实关联',answer);self.assertEqual(self.fields(w),[])

    def test_valid_agenda_aggregates_one_parent_preserving_submitter(self):
        w=self.fixture();agenda={'来源提报':1,'提报人':'original-reporter','议题':'有效议题','新增参会人':'新增甲'}
        for _ in range(2):materialize(w.db,{'week':'2026-11-30','agenda':[agenda]})
        p=self.fields(w)[0];self.assertEqual(len(self.fields(w)),1);self.assertEqual(p['预期开会时间'],'2026-11-30下午')
        self.assertEqual(p['负责人'],'负责人乙');self.assertEqual(p['议题来源'][0]['提报人'],'original-reporter');self.assertIn('新增甲',p['必选参会人'])

    def test_missing_actor_is_not_replaced_with_responsible_person(self):
        w=self.fixture();ref=self.ref();ref.pop('collection_actor');answer=asyncio.run(record(w,ref,'通过','需要开会','m'))
        self.assertIn('来源尚未定位',answer);self.assertEqual(self.fields(w),[])

    def test_collection_reply_uses_agenda_count_unless_duration_explicit(self):
        for changes,wanted in [({},'80分钟'),({'时长分钟':90},'90分钟')]:
            w=self.fixture(changes)
            for i in range(4):
                p={'目标周':'2026-11-30','业务决策会议事项提报':'议题'+str(i)}
                w.db.execute("INSERT INTO meeting_submissions(sender,kind,fields,status) VALUES('original-reporter','业务决策会议事项提报',?,'待核对')",(json.dumps(p),))
            w.db.commit();asyncio.run(record(w,self.ref('业务决策会'),'通过','需要开会','m'))
            self.assertEqual(self.fields(w)[0]['预计时长'],wanted)

    def test_unconfirmed_voice_name_ambiguity_is_not_merged(self):
        w=self.fixture({'会议名称':'授奖会'});answer=asyncio.run(record(w,self.ref('收缴会'),'通过','授奖会需要开','m'))
        self.assertIn('名称需核实',answer);self.assertEqual(self.fields(w),[])

    def test_explicitly_confirmed_voice_correction_stays_in_its_inquiry(self):
        w=self.fixture({'会议名称':'授奖会'});ref=self.ref('收缴会');ref['confirmed_name_alias']={'heard':'授奖会','canonical':'收缴会','source':'用户明确纠正本轮语音识别'}
        asyncio.run(record(w,ref,'通过','授奖会需要开','m'));p=self.fields(w)[0]
        self.assertEqual(p['会议名称'],'收缴会');self.assertEqual(p['预期开会时间'],'2026-12-01下午')


if __name__=='__main__':unittest.main()
