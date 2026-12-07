import asyncio,json,sqlite3,unittest
from datetime import datetime
from types import SimpleNamespace as N
from unittest.mock import AsyncMock,patch
from meeting_policy import TZ
from scheduling_graph import ADMIN
from collection_defaults import defaults,prefill_fields,question,record
from collection_prefill import save


class FridayHandoff(unittest.TestCase):
    def fixture(self,changes=None):
        db=sqlite3.connect(':memory:');self.addCleanup(db.close)
        from meeting_intake import initialize
        initialize(db);db.execute('CREATE TABLE meetings(id TEXT,week TEXT,owner TEXT,payload TEXT)')
        return N(db=db,extract=AsyncMock(return_value={'变更':changes or {}}))

    def test_all_four_questions_request_information_before_default(self):
        for topic in ('业务决策会','收缴会','人事会','中台运营会'):
            text=question(topic,'2026-11-30')
            for value in ('默认会议名称','默认意向时间','默认负责人','默认参会人','默认时长','待核对会议'):self.assertIn(value,text)
            self.assertIn('无调整的资料将沿用上述默认信息',text)

    def test_explicit_24h_clock_overrides_default_morning(self):
        w=self.fixture({'具体开始时间':'16:00','意向日期':'2026-12-03'})
        ref={'topic':'中台运营会','week':'2026-11-30','collection_actor':'contact'}
        asyncio.run(record(w,ref,'修改','周四16:00开始','reply'))
        p=json.loads(w.db.execute('SELECT fields FROM meeting_submissions').fetchone()[0]);self.assertEqual(p['预期开会时间'],'2026-12-03 16:00')
        self.assertEqual(w.db.execute('SELECT state FROM meeting_drafts_v2').fetchone()[0],'待核对')

    def test_unfilled_eligible_fields_use_defaults_and_prompt_admin(self):
        w=self.fixture();ref={'topic':'收缴会','week':'2026-11-30','collection_actor':'contact'}
        answer=asyncio.run(record(w,ref,'通过','需要开会','reply'))
        p=json.loads(w.db.execute('SELECT fields FROM meeting_submissions').fetchone()[0])
        self.assertEqual(p['预期开会时间'],'2026-12-01下午');self.assertEqual(p['预计时长'],'120分钟');self.assertEqual(p['负责人'],'示例成员016')
        self.assertIn('负责人：示例成员016',answer);self.assertNotIn('名称全部确认',answer)

    def test_missing_unverified_participants_go_to_admin_node_not_silent_draft(self):
        w=self.fixture();p=prefill_fields(defaults('中台运营会','2026-11-30'));p['必选参会人']=''
        answer=save(w.db,'contact','中台运营会',p,'m',current=datetime(2026,11,27,14,tzinfo=TZ))
        self.assertEqual(w.db.execute('SELECT state FROM meeting_drafts_v2').fetchone()[0],'草稿')
        self.assertEqual(w.db.execute('SELECT status FROM meeting_submissions').fetchone()[0],'草稿')
        data=json.loads(w.db.execute('SELECT fields FROM meeting_submissions').fetchone()[0]);self.assertIn('必选参会人',data['待补字段']);self.assertIn('尚不能纳入排期',answer)

    def test_explicit_open_without_agenda_generates_pending_meeting(self):
        w=self.fixture();ref={'topic':'业务决策会','week':'2026-11-30','collection_actor':'contact'}
        with patch('collection_prefill.datetime') as clock:
            clock.now.return_value=datetime(2026,11,27,14,tzinfo=TZ)
            answer=asyncio.run(record(w,ref,'通过','需要开会','reply'))
        self.assertIn('会议已生成',answer);self.assertEqual(w.db.execute("SELECT count(*) FROM meeting_submissions WHERE kind='会议提报'").fetchone()[0],1)
        self.assertEqual(json.loads(w.db.execute('SELECT payload FROM meetings').fetchone()[0])['议题'],['待补充'])

    def test_admin_query_labels_pending_stage_instead_of_only_draft(self):
        from meeting_query_scope import submission_report
        w=self.fixture();ref={'topic':'收缴会','week':'2026-11-30','collection_actor':'contact'}
        with patch('collection_prefill.datetime') as clock:
            clock.now.return_value=datetime(2026,11,27,14,tzinfo=TZ)
            asyncio.run(record(w,ref,'通过','需要开会','reply'))
        answer=submission_report(w.db,ADMIN,'2026-11-30');self.assertIn('会议状态：待安排',answer)
