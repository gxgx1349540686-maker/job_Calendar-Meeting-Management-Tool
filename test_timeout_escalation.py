import asyncio,sqlite3,unittest
from datetime import datetime,timedelta
from types import SimpleNamespace
from approval_jobs import TZ,track,tick
from scheduling_graph import ADMIN
class Timeouts(unittest.TestCase):
 def test_escalates_once_then_stops(self):
  db=sqlite3.connect(':memory:');t=datetime(2026,11,27,21,tzinfo=TZ)
  key=track(db,'test','person','某人','核对问题',None,{'kind':'custom'},sent=True,current=t)
  db.execute("UPDATE approval_jobs SET attempts=3,next_at=? WHERE id=?",((t+timedelta(minutes=45)).isoformat(),key));db.commit()
  workflow=SimpleNamespace(db=db)
  asyncio.run(tick(workflow,None,t+timedelta(minutes=45)))
  self.assertEqual(db.execute('SELECT state FROM approval_jobs WHERE id=?',(key,)).fetchone()[0],'超时停止')
  escalation=db.execute('SELECT id FROM approval_jobs WHERE recipient=?',(ADMIN,)).fetchone()[0]
  db.execute("UPDATE approval_jobs SET attempts=3,state='待回复',next_at=? WHERE id=?",(t.isoformat(),escalation));db.commit()
  asyncio.run(tick(workflow,None,t+timedelta(minutes=90)))
  asyncio.run(tick(workflow,None,t+timedelta(minutes=91)))
  self.assertEqual(db.execute('SELECT COUNT(*) FROM approval_jobs').fetchone()[0],2)
  db.close()
