import json,sqlite3,unittest
from types import SimpleNamespace
from unittest.mock import patch
from final_amendments import initialize,publish,basis,register
from agent_state import input_version
from scheduling_graph import ADMIN
class FinalChain(unittest.TestCase):
 def test_only_organization_resent_before_release(self):
  db=sqlite3.connect(':memory:')
  db.executescript('CREATE TABLE meetings(id TEXT,week TEXT,payload TEXT,owner TEXT);CREATE TABLE schedule_runs(week TEXT,revision TEXT,payload TEXT,status TEXT);CREATE TABLE schedule_admin_confirmations(week TEXT,revision TEXT);CREATE TABLE schedule_review_queue(week TEXT,revision TEXT,role TEXT,recipient TEXT,state TEXT,PRIMARY KEY(week,revision,role));CREATE TABLE schedule_reviewer_feedback(mid TEXT,week TEXT,revision TEXT,userid TEXT,decision TEXT);CREATE TABLE review_recipients(role TEXT,userid TEXT,name TEXT,verified INTEGER);')
  week='2026-11-30';state=json.dumps({'week':week,'meetings':[],'rows':[],'issues':[]})
  for rev in ('old','new'):db.execute('INSERT INTO schedule_runs VALUES(?,?,?,?)',(week,rev,state,'待核对'))
  for role,person,decision in [('部门领导','lead','通过'),('组织负责人','final','修改')]:
   db.execute('INSERT INTO schedule_review_queue VALUES(?,?,?,?,?)',(week,'old',role,person,'已通过' if decision=='通过' else '要求修改'))
   db.execute('INSERT INTO schedule_reviewer_feedback VALUES(?,?,?,?,?)',(person,week,'old',person,decision))
   db.execute('INSERT INTO review_recipients VALUES(?,?,?,1)',(role,person,role))
  db.execute('INSERT INTO schedule_admin_confirmations VALUES(?,?)',(week,'new'));db.commit()
  origin=basis(db,week,'old');register(db,week,'new',origin)
  sent=[]
  def cli(args):sent.append(json.loads(args[-1]));return {'success':True}
  w=SimpleNamespace(db=db,ledgers={'运营':SimpleNamespace(cli=cli)})
  with patch('publication_bundle.send') as release:
   publish(w,ADMIN,week);release.assert_not_called()
   self.assertEqual([p['chat_id'] for p in sent],['final'])
   publish(w,ADMIN,week);self.assertEqual(len(sent),1)
   db.execute("UPDATE schedule_review_queue SET state='已通过' WHERE revision='new' AND role='组织负责人'");db.commit()
   publish(w,ADMIN,week);release.assert_called_once()
  db.close()
