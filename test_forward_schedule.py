import json,tempfile,unittest
from types import SimpleNamespace
from unittest.mock import patch
import test_agent_contracts
from publication_bundle import deliver_published
from scheduling_graph import ADMIN
class Forward(unittest.TestCase):
 def test_official_snapshot_resend_and_recipient(self):
  with tempfile.TemporaryDirectory() as folder:
   w=test_agent_contracts.Contracts().fixture(folder);db=w.db
   db.execute("INSERT INTO schedule_runs VALUES('2026-11-23','draft-new','{}','草稿')")
   db.execute('CREATE TABLE verified_contacts(name TEXT,userid TEXT)');db.execute("INSERT INTO verified_contacts VALUES('示例成员016','test-luo')");db.commit();sent=[]
   def cli(args):
    if args[0]=='media':return {'media_id':'demo'}
    sent.append(json.loads(args[-1]));return {'success':True}
   w.ledgers={'运营':SimpleNamespace(cli=cli)}
   with patch('lead_review.render',side_effect=lambda s,r,p,**kw:p.write_bytes(b'demo')):
    deliver_published(w,ADMIN,'2026-11-23','one','示例成员016')
    deliver_published(w,ADMIN,'2026-11-23','one','示例成员016');self.assertEqual(len(sent),2)
    deliver_published(w,ADMIN,'2026-11-23','two','示例成员016');self.assertEqual(len(sent),4)
   self.assertTrue(all(p['chat_id']=='test-luo' for p in sent))
   self.assertEqual({r[0] for r in db.execute('SELECT revision FROM publication_parts')},{'r1'})
   db.close()

 def test_business_meeting_anchor_without_schedule(self):
  import sqlite3
  from special_inquiries import valid_anchor
  from agent_state import input_version
  db=sqlite3.connect(':memory:');db.execute('CREATE TABLE meetings(id TEXT,week TEXT,payload TEXT)')
  db.execute("INSERT INTO meetings VALUES('m','2026-11-30','{}')");db.commit()
  anchor='input:'+input_version(db,'2026-11-30')
  self.assertTrue(valid_anchor(db,'2026-11-30',anchor))
  db.execute("UPDATE meetings SET payload='changed'");db.commit()
  self.assertFalse(valid_anchor(db,'2026-11-30',anchor));db.close()
