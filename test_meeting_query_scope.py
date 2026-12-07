import asyncio,json,sqlite3,unittest
from datetime import datetime,timezone,timedelta
from types import SimpleNamespace as N
from unittest.mock import AsyncMock,patch
from scheduling_graph import ADMIN
from meeting_query_scope import query_week,submission_query,submission_report,record_week
from meeting_pending_router import handle,conflict_answer
from multi_meetings import submissions

TZ=timezone(timedelta(hours=8))
NOW=datetime(2026,11,30,10,tzinfo=TZ)


class QueryScope(unittest.TestCase):
    def fixture(self):
        db=sqlite3.connect(':memory:');self.addCleanup(db.close)
        db.executescript('''CREATE TABLE meetings(id TEXT,week TEXT,owner TEXT,payload TEXT);
        CREATE TABLE meeting_submissions(id INTEGER,sender TEXT,kind TEXT,fields TEXT,status TEXT,created_at TEXT);
        CREATE TABLE meeting_collection(week TEXT,topic TEXT,result TEXT);
        CREATE TABLE approval_jobs(id INTEGER,name TEXT,reference TEXT);
        CREATE TABLE approval_job_replies(job INTEGER,raw TEXT,result TEXT);
        CREATE TABLE bu_schedule_import(week_start TEXT,title TEXT);
        CREATE TABLE schedule_runs(week TEXT,revision TEXT,payload TEXT);''')
        legacy={'会议名称':'旧周经营会','预期开会时间':'周四下午3点','必选参会人':'甲'}
        db.execute('INSERT INTO meeting_submissions VALUES(1,?,?,?,?,?)',('old','会议提报',json.dumps(legacy),'待管理员核对','2026-11-20 07:11:12'))
        for i,(topic,name,decision,raw) in enumerate([('业务决策会','负责人乙','通过','需要开会'),('中台运营会','审批人乙','通过','需要开会'),('人事会','负责人丙','拒绝','本周不开会'),('收缴会','示例成员011','通过','需要开会')],1):
            ref={'purpose':'meeting_collection','week':'2026-11-30','topic':topic}
            db.execute('INSERT INTO meeting_collection VALUES(?,?,?)',('2026-11-30',topic,decision))
            db.execute('INSERT INTO approval_jobs VALUES(?,?,?)',(i,name,json.dumps(ref)))
            db.execute('INSERT INTO approval_job_replies VALUES(?,?,?)',(i,raw,json.dumps({'决定':decision})))
        db.executemany('INSERT INTO bu_schedule_import VALUES(?,?)',[('2026-11-30','BU'+str(i)) for i in range(7)]+[('2026-11-30','BU待定安排（暂定保守占用）')]*3)
        old={'rows':[{'id':'old','title':'旧收缴会','date':'2026-11-25','start':'13:40','end':'15:40'}], 'blocks':[['2026-11-25','旧BU','13:40','17:30']]}
        db.execute('INSERT INTO schedule_runs VALUES(?,?,?)',('2026-11-23','old',json.dumps(old)))
        db.commit();return db

    def test_actual_three_queries_are_whole_list_reads(self):
        for text in ['请告诉我1130这周的会议提报情况','我说的是11月30日这个周的会议提报情况','本周提报的会议有哪些']:
            self.assertTrue(submission_query(text));self.assertEqual(query_week(text,NOW),'2026-11-30')

    def test_writes_mixed_requests_conflicts_and_agenda_not_swallowed(self):
        for text in ['查询本周会议提报并发送给管理员','修改本周提报的会议','本周提报的会议哪里冲突','查询业务决策议题提报情况','本周提报的会议是否可以取消','我要登记会议提报情况','为什么我的会议提报信息丢失']:
            self.assertFalse(submission_query(text))

    def test_explicit_relative_and_ambiguous_weeks(self):
        self.assertEqual(query_week('查看2026-12-07当周会议提报',NOW),'2026-12-07')
        self.assertEqual(query_week('查看上周会议提报',NOW),'2026-11-23')
        self.assertEqual(query_week('查看下周会议提报',NOW),'2026-12-07')
        self.assertIsNone(query_week('查看11月23日和11月30日的提报',NOW))

    def test_original_creation_cycle_attributes_legacy_without_target(self):
        db=self.fixture();self.assertEqual(submissions(db,ADMIN,'2026-11-30'),[])
        self.assertEqual([r['名称'] for r in submissions(db,ADMIN,'2026-11-23')],['旧周经营会'])

    def test_explicit_legacy_date_and_link_are_used(self):
        db=self.fixture()
        self.assertEqual(record_week(db,{'预期开会时间':'2026_11_17下午13:40'}),'2026-11-16')
        db.execute('INSERT INTO meetings VALUES(?,?,?,?)',('submission-7','2026-11-23','owner','{}'))
        self.assertEqual(record_week(db,{},submission=7),'2026-11-23')
        self.assertIsNone(record_week(db,{}))

    def test_intents_preserved_without_creating_completed_submissions(self):
        db=self.fixture();before=list(db.iterdump());answer=submission_report(db,ADMIN,'2026-11-30')
        for value in ['暂无已登记会议','业务决策会（负责人乙）：需要开展','中台运营会（审批人乙）：需要开展','收缴会（示例成员011）：需要开展','人事会（负责人丙）：不开','7场明确会议、3项待定占用','不计入示例城市会议提报']:self.assertIn(value,answer)
        self.assertNotIn('旧周经营会',answer);self.assertEqual(before,list(db.iterdump()))

    def test_ordinary_users_do_not_receive_internal_intent_summary(self):
        answer=submission_report(self.fixture(),'viewer','2026-11-30')
        self.assertNotIn('原回复',answer);self.assertNotIn('负责人乙',answer)

    def test_latest_actual_queries_cannot_be_stolen_by_model_or_old_cache(self):
        db=self.fixture();w=N(db=db,extract=AsyncMock(side_effect=AssertionError('explicit read must not call stale pending classifier')))
        db.execute('CREATE TABLE meeting_interaction_receipts(mid TEXT,userid TEXT,reply TEXT,PRIMARY KEY(mid,userid))')
        db.execute('INSERT INTO meeting_interaction_receipts VALUES(?,?,?)',('cached',ADMIN,'11月25日旧冲突'))
        with patch('meeting_query_scope.query_week',side_effect=lambda text:query_week(text,NOW)):
            for text in ['请告诉我1130这周的会议提报情况','我说的是11月30日这个周的会议提报情况','本周提报的会议有哪些']:
                answer=asyncio.run(handle(w,None,ADMIN,'cached',text));self.assertIn('需要开展',answer);self.assertNotIn('11月25日',answer)
        w.extract.assert_not_awaited()

    def test_conflict_query_never_falls_back_to_another_week(self):
        db=self.fixture();answer=conflict_answer(db,'11月30日当周哪些会议重叠')
        self.assertIn('2026-11-30当周尚无',answer);self.assertNotIn('旧收缴会',answer)

    def test_historical_conflict_remains_available_when_explicit(self):
        db=self.fixture();answer=conflict_answer(db,'11月23日那周旧收缴会与什么重叠')
        self.assertIn('2026-11-25',answer);self.assertIn('旧BU',answer)


if __name__=='__main__':unittest.main()
