import sqlite3,unittest
from types import SimpleNamespace
from registration_notice import send
from scheduling_graph import ADMIN
class Notice(unittest.TestCase):
 def test_independent_notice_and_no_replay(self):
  db=sqlite3.connect(':memory:');calls=[]
  def cli(args):calls.append(args);return {'success':True}
  w=SimpleNamespace(db=db,ledgers={'运营':SimpleNamespace(cli=cli)})
  self.assertIn('管理员',send(w,'other','bad','2026-11-30'));self.assertEqual(calls,[])
  self.assertIn('已发送',send(w,ADMIN,'one','2026-11-30'));send(w,ADMIN,'one','2026-11-30');self.assertEqual(len(calls),1);db.close()
