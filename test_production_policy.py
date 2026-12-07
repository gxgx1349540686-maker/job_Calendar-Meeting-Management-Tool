import asyncio,json,sqlite3,unittest
from datetime import datetime,timedelta
from types import SimpleNamespace as N
from unittest.mock import AsyncMock
from scheduling_graph import ADMIN
from meeting_policy import TZ

class ProductionPolicy(unittest.TestCase):
 def test_real_fifteen_minute_interval(self):
  from approval_jobs import track
  d=sqlite3.connect(':memory:');self.addCleanup(d.close);current=datetime(2026,11,27,21,tzinfo=TZ)
  n=track(d,'s','recipient','核对人','问题',None,{'kind':'custom'},sent=True,current=current)
  self.assertEqual(datetime.fromisoformat(d.execute('SELECT next_at FROM approval_jobs WHERE id=?',(n,)).fetchone()[0]),current+timedelta(minutes=15))
 def test_admin_account_does_not_impersonate_owner_reply(self):
  from approval_jobs import track,handle
  d=sqlite3.connect(':memory:');self.addCleanup(d.close);track(d,'s','actual-owner','负责人','问题',None,{'kind':'custom','purpose':'decision_owner_check'})
  w=N(db=d,extract=AsyncMock());result=asyncio.run(handle(w,None,ADMIN,'m','确认'))
  self.assertIsNone(result);w.extract.assert_not_awaited();self.assertEqual(d.execute('SELECT state FROM approval_jobs').fetchone()[0],'待发送')
 def test_admin_account_does_not_read_other_contact_pending_inquiry(self):
  from special_inquiries import initialize,handle
  d=sqlite3.connect(':memory:');self.addCleanup(d.close);initialize(d)
  d.execute("INSERT INTO special_inquiries VALUES(1,'s','2026-11-30','r','m','real-person','负责人','事项','问题','待回复')");d.commit()
  w=N(db=d,extract=AsyncMock());result=asyncio.run(handle(w,None,ADMIN,'m','确认'))
  self.assertIsNone(result);w.extract.assert_not_awaited()
 def test_admin_does_not_answer_duplicate_check_as_responsible(self):
  import meeting_duplicates as dup
  from special_inquiries import initialize
  d=sqlite3.connect(':memory:');self.addCleanup(d.close);initialize(d);dup.initialize(d)
  d.execute("INSERT INTO special_inquiries VALUES(1,'s','2026-11-30','r','m','responsible','负责人','同名会议重复核对','问题','待回复')")
  d.execute("INSERT INTO meeting_duplicate_check_inquiries VALUES(1,'case','负责人',NULL)");d.commit()
  w=N(db=d,extract=AsyncMock());result=asyncio.run(dup.handle(w,None,ADMIN,'m','这两条重复'))
  self.assertIsNone(result);w.extract.assert_not_awaited()
 def test_formal_bu_deadline_is_sunday_seventeen(self):
  from schedule_preview_flow import bu_deadline
  t=datetime(2026,11,29,14,tzinfo=TZ);self.assertEqual(bu_deadline('2026-11-30',t),t.replace(hour=17))
 def test_formal_scheduler_has_one_bu_owner_and_keeps_existing_jobs(self):
  import inspect,app,meeting_collection
  source=inspect.getsource(app.run);collection=inspect.getsource(meeting_collection.dispatch)
  self.assertNotIn('test_sandbox',source);self.assertNotIn('dispatch_bu',collection);self.assertNotIn('dispatch_default_plan',collection)
  for name in ('group_timer.dispatch','decision_tick','approval_jobs.tick','resume_plans','dispatch_notices','weekly_orchestrator.tick','operations_digest.dispatch','enable_reminders'):self.assertIn(name,source)

