import asyncio,json,sqlite3,tempfile,unittest
from pathlib import Path
from types import SimpleNamespace
from durable_plan import initialize,drain
class Plans(unittest.TestCase):
 def fixture(self,path):
  db=sqlite3.connect(path);initialize(db)
  db.execute('CREATE TABLE IF NOT EXISTS action_reviews(id INTEGER PRIMARY KEY,userid TEXT,kind TEXT,payload TEXT,state TEXT)')
  return db
 def test_dependency_restart_and_independent_action(self):
  with tempfile.TemporaryDirectory() as folder:
   path=str(Path(folder)/'test.db');db=self.fixture(path)
   db.execute("INSERT INTO agent_plans VALUES('p','u','mid','请求','2026-11-30')")
   for i,action in enumerate([{'工具':'修改会议'},{'工具':'状态查询','依赖':['1']},{'工具':'状态查询'}]):
    db.execute('INSERT INTO agent_plan_actions VALUES(?,?,?,?,?,?,?)',('p',str(i+1),i,json.dumps(action),'待依赖','','[]'))
   db.commit();seen=[]
   async def dispatch(action):
    seen.append(action['工具'])
    if action['工具']=='修改会议':
     db.execute("INSERT INTO action_reviews VALUES(1,'u','修改会议','{}','待确认')");db.commit()
    return ['工具回复']
   asyncio.run(drain(SimpleNamespace(db=db),'p',dispatch))
   self.assertEqual(seen,['修改会议','状态查询'])
   self.assertEqual(dict(db.execute('SELECT id,state FROM agent_plan_actions'))['2'],'待依赖')
   db.close();db=self.fixture(path)
   db.execute("UPDATE action_reviews SET state='已执行' WHERE id=1");db.commit()
   asyncio.run(drain(SimpleNamespace(db=db),'p',dispatch))
   self.assertEqual(len(seen),3)
   asyncio.run(drain(SimpleNamespace(db=db),'p',dispatch));self.assertEqual(len(seen),3)
   db.close()
 def test_unknown_write_never_retried(self):
  db=self.fixture(':memory:');db.execute("INSERT INTO agent_plans VALUES('p','u','mid','请求','2026-11-30')")
  db.execute("INSERT INTO agent_plan_actions VALUES('p','1',0,?,'待依赖','','[]')",(json.dumps({'工具':'修改会议'}),));db.commit();calls=[]
  async def fail(action):calls.append(1);raise TimeoutError('unknown')
  asyncio.run(drain(SimpleNamespace(db=db),'p',fail));asyncio.run(drain(SimpleNamespace(db=db),'p',fail))
  self.assertEqual(len(calls),1)
  state,result=db.execute('SELECT state,result FROM agent_plan_actions').fetchone()
  self.assertEqual(state,'结果待核对');self.assertIn('TimeoutError',result)
  from durable_plan import display_action_result
  answer=display_action_result('1',state,result)
  self.assertIn('结果未知',answer);self.assertIn('暂不重复执行',answer);self.assertNotIn('TimeoutError',answer);db.close()

 def test_paused_plan_prevents_confirmation(self):
  from durable_plan import manage,review_allowed
  db=self.fixture(':memory:');db.execute("INSERT INTO agent_plans VALUES('p','u','mid','request','2026-11-30')")
  db.execute("INSERT INTO agent_plan_actions VALUES('p','1',0,'{}','待确认','','[7]')");db.commit()
  with self.assertRaises(ValueError):manage(db,'other','p','取消')
  manage(db,'u','p','暂停');self.assertFalse(review_allowed(db,7))
  manage(db,'u','p','恢复');self.assertTrue(review_allowed(db,7))
  manage(db,'u','p','取消');self.assertFalse(review_allowed(db,7));db.close()
