"""Current-version and duplicate-confirmation invariants, independent of model output."""
import asyncio,json,sqlite3,unittest
from types import SimpleNamespace as N
from unittest.mock import AsyncMock
from scheduling_graph import ADMIN
from review_scope import tasks,retire,reconcile
from meeting_pending_router import understand,context

class ReviewScope(unittest.TestCase):
 def fixture(self):
  db=sqlite3.connect(':memory:');self.addCleanup(db.close)
  db.executescript('CREATE TABLE schedule_runs(week TEXT,revision TEXT,payload TEXT);CREATE TABLE schedule_review_queue(week TEXT,revision TEXT,role TEXT,recipient TEXT,state TEXT);CREATE TABLE review_recipients(role TEXT,userid TEXT,name TEXT,verified INTEGER);')
  db.execute("INSERT INTO review_recipients VALUES('组织负责人','reviewer','审核人甲',1)")
  for revision,state in [('old','要求修改'),('latest','已送达待审核')]:
   db.execute('INSERT INTO schedule_runs VALUES(?,?,?)',('2026-12-07',revision,json.dumps({'rows':[],'blocks':[]})))
   db.execute('INSERT INTO schedule_review_queue VALUES(?,?,?,?,?)',('2026-12-07',revision,'组织负责人','reviewer',state))
  db.commit();return N(db=db,extract=AsyncMock(side_effect=AssertionError('unique approval must bind without inventing a new task')))

 def test_only_current_version_is_actionable(self):
  w=self.fixture();self.assertEqual(tasks(w.db,'reviewer'),[('2026-12-07','latest','组织负责人','已送达待审核')])
  self.assertEqual(len(context(w.db,'reviewer')['本人已收待审核']),1)

 def test_natural_confirmation_does_not_create_records(self):
  w=self.fixture();before=list(w.db.iterdump())
  for phrase in ('通过','确认','两份都通过','全部确认','确认会议内容'):
   with self.subTest(phrase=phrase):
    result=asyncio.run(understand(w,'reviewer',phrase));self.assertEqual(result['意图'],'审核回复');self.assertEqual(result['目标周'],'2026-12-07')
  self.assertEqual(before,list(w.db.iterdump()));w.extract.assert_not_awaited()

 def test_repeated_confirmation_of_approved_version_is_still_same_object(self):
  w=self.fixture();w.db.execute("UPDATE schedule_review_queue SET state='已通过' WHERE revision='latest'");w.db.commit()
  result=asyncio.run(understand(w,'reviewer','通过'));self.assertEqual(result['意图'],'审核回复');self.assertEqual(result['目标周'],'2026-12-07')
  self.assertEqual(w.db.execute('SELECT COUNT(*) FROM schedule_review_queue').fetchone()[0],2)

 def test_superseded_pending_stops_and_history_remains(self):
  from approval_jobs import track
  w=self.fixture();track(w.db,'old','reviewer','审核人甲','旧问题',None,{'kind':'formal_review','week':'2026-12-07','revision':'old'})
  reconcile(w.db);reconcile(w.db)
  self.assertEqual(w.db.execute("SELECT state FROM approval_jobs").fetchone()[0],'旧版已停止')
  self.assertEqual(w.db.execute("SELECT state FROM schedule_review_queue WHERE revision='old'").fetchone()[0],'旧版已停止')
  self.assertEqual(w.db.execute('SELECT COUNT(*) FROM schedule_review_queue').fetchone()[0],2)

 def test_stale_retirement_cannot_stop_current_task(self):
  w=self.fixture();retire(w.db,'2026-12-07','old')
  self.assertEqual(w.db.execute("SELECT state FROM schedule_review_queue WHERE revision='latest'").fetchone()[0],'已送达待审核')

 def test_multiple_real_weeks_and_conditional_language_still_use_semantics(self):
  w=self.fixture();w.extract=AsyncMock(return_value={'意图':'澄清'})
  for phrase in ('不通过','如果修改了就通过','确认收到但没看','只确认第一项'):
   self.assertEqual(asyncio.run(understand(w,'reviewer',phrase))['意图'],'澄清')
  w.db.execute("INSERT INTO schedule_runs VALUES('2026-12-14','next','{}')")
  w.db.execute("INSERT INTO schedule_review_queue VALUES('2026-12-14','next','组织负责人','reviewer','已送达待审核')");w.db.commit()
  self.assertEqual(asyncio.run(understand(w,'reviewer','通过'))['意图'],'澄清')

