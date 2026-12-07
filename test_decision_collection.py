import asyncio,json,sqlite3,unittest
from types import SimpleNamespace
from datetime import datetime
from meeting_intake import initialize
from decision_collection import tick,materialize
from approval_jobs import TZ
class Decisions(unittest.TestCase):
 def test_single_check_and_idempotent_default(self):
  db=sqlite3.connect(':memory:');initialize(db)
  db.execute('CREATE TABLE meetings(id TEXT,week TEXT,owner TEXT,payload TEXT)')
  agenda={'目标周':'2026-11-30','业务决策会议事项提报':'测试议题'}
  db.execute('INSERT INTO meeting_submissions(sender,kind,fields,status) VALUES(?,?,?,?)',('u','业务决策会议事项提报',json.dumps(agenda),'待核对'));db.commit()
  w=SimpleNamespace(db=db);t=datetime(2026,11,27,21,tzinfo=TZ)
  asyncio.run(tick(w,None,t));asyncio.run(tick(w,None,t))
  self.assertEqual(db.execute('SELECT COUNT(*) FROM approval_jobs').fetchone()[0],1)
  ref=json.loads(db.execute('SELECT reference FROM approval_jobs').fetchone()[0])
  materialize(db,ref);materialize(db,ref)
  self.assertEqual(db.execute("SELECT COUNT(*) FROM meeting_submissions WHERE kind='会议提报'").fetchone()[0],1)
  self.assertEqual(db.execute('SELECT COUNT(*) FROM meetings').fetchone()[0],1)
  saved=json.loads(db.execute("SELECT fields FROM meeting_submissions WHERE kind='会议提报'").fetchone()[0])
  self.assertEqual(saved['议题'],['测试议题'])
  self.assertEqual(saved['议题来源'][0]['来源提报'],1)
  db.close()

 def test_existing_meeting_creates_version_bound_merge_preview(self):
  db=sqlite3.connect(':memory:');initialize(db)
  db.execute('CREATE TABLE meetings(id TEXT,week TEXT,owner TEXT,payload TEXT)')
  original=json.dumps({'名称':'业务决策会','议题':['原议题'],'时长分钟':60,'时长来源':'默认'})
  db.execute('INSERT INTO meetings VALUES(?,?,?,?)',('m','2026-11-30','u',original));db.commit()
  ref={'week':'2026-11-30','agenda':[{'来源提报':1,'提报人':'u','议题':'新议题','新增参会人':'默认参会人'}]}
  from decision_collection import initialize as schema
  schema(db);materialize(db,ref);materialize(db,ref)
  self.assertEqual(db.execute('SELECT COUNT(*) FROM action_reviews').fetchone()[0],1)
  self.assertEqual(db.execute('SELECT payload FROM meetings').fetchone()[0],original)
  changes=json.loads(db.execute('SELECT payload FROM action_reviews').fetchone()[0])['变更']
  self.assertEqual(changes['议题'],['原议题','新议题']);db.close()
