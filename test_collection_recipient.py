import asyncio,json,sqlite3,unittest
from datetime import datetime
from types import SimpleNamespace as N
from unittest.mock import AsyncMock,patch
import meeting_collection as collection
from scheduling_graph import ADMIN
from meeting_policy import TZ

EXTRA=[{'topic':'收缴会','name':'示例成员011','send_authorized':True,'source':'用户明确要求','default':None}]
class CollectionRecipient(unittest.TestCase):
 def fixture(self,verified=True):
  d=sqlite3.connect(':memory:');self.addCleanup(d.close);collection.initialize(d)
  d.execute('CREATE TABLE verified_contacts(name TEXT,userid TEXT)')
  if verified:d.execute("INSERT INTO verified_contacts VALUES('示例成员011','verified-li')")
  d.commit();return N(db=d),N(send_message=AsyncMock())
 def test_added_collection_question_shares_trigger_without_reasking_original_people(self):
  w,b=self.fixture();t=datetime(2026,11,27,14,tzinfo=TZ)
  for topic,uid in collection.PEOPLE.items():w.db.execute('INSERT INTO meeting_collection(week,topic,userid,result) VALUES(?,?,?,?)',('2026-11-30',topic,uid,'已回复'))
  w.db.commit()
  with patch('meeting_collection.extra_rules',return_value=EXTRA):
   asyncio.run(collection.dispatch(w.db,b,ADMIN,t));asyncio.run(collection.dispatch(w.db,b,ADMIN,t))
  row=w.db.execute('SELECT kind,payload,state FROM action_reviews').fetchone();params=json.loads(row[1])
  self.assertEqual(row[0],'发起审批请求');self.assertEqual(params['接收人'],'示例成员011');self.assertIn('是否安排收缴会',params['问题']);self.assertEqual(row[2],'待确认');self.assertIsNone(params['超时默认']);self.assertEqual(w.db.execute('SELECT COUNT(*) FROM action_reviews').fetchone()[0],1);self.assertEqual(b.send_message.await_count,1)
  self.assertIn(params['问题'],b.send_message.call_args.args[1]['markdown']['content'])
  self.assertFalse(w.db.execute("SELECT 1 FROM sqlite_master WHERE name='approval_jobs'").fetchone())

 def test_not_before_original_collection_trigger(self):
  w,b=self.fixture()
  with patch('meeting_collection.extra_rules',return_value=EXTRA):asyncio.run(collection.dispatch(w.db,b,ADMIN,datetime(2026,11,27,13,59,tzinfo=TZ)))
  self.assertEqual(w.db.execute('SELECT COUNT(*) FROM meeting_collection').fetchone()[0],0)
 def test_unknown_or_ambiguous_contact_is_not_sent(self):
  for verified,extra in [(False,False),(True,True)]:
   w,b=self.fixture(verified)
   if extra:w.db.execute("INSERT INTO verified_contacts VALUES('示例成员011','conflicting-li')");w.db.commit()
   with patch('meeting_collection.extra_rules',return_value=EXTRA):self.assertNotIn('收缴会',collection.recipients(w.db))
 def test_registration_is_only_an_inquiry_not_a_new_meeting(self):
  w,b=self.fixture()
  with patch('meeting_collection.extra_rules',return_value=EXTRA):asyncio.run(collection.dispatch(w.db,b,ADMIN,datetime(2026,11,27,14,tzinfo=TZ)))
  self.assertFalse(w.db.execute("SELECT 1 FROM sqlite_master WHERE name='meetings'").fetchone())
