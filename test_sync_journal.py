import sqlite3,unittest
from sync_journal import step
class Journal(unittest.TestCase):
 def test_success_skipped_and_unknown_stops(self):
  db=sqlite3.connect(':memory:');calls=[]
  def good():calls.append('good');return 'verified'
  def bad():calls.append('bad');raise TimeoutError('unknown')
  self.assertEqual(step(db,1,'v1','calendar',good),'verified')
  self.assertEqual(step(db,1,'v1','calendar',good),'verified')
  with self.assertRaises(TimeoutError):step(db,1,'v1','group',bad)
  with self.assertRaises(ValueError):step(db,1,'v1','group',bad)
  self.assertEqual(calls,['good','bad']);db.close()

 def test_partial_publication_can_resume_only_absent_parts(self):
  from sync_journal import initialize,reconcile
  db=sqlite3.connect(':memory:');initialize(db)
  db.execute('CREATE TABLE publication_parts(publication TEXT,part TEXT,state TEXT)')
  db.execute("INSERT INTO publication_parts VALUES('post-change-1','文字','已发送')")
  db.execute("INSERT INTO post_sync_steps VALUES(1,'v','群图文','结果待核对','render failed')");db.commit()
  reconcile(db,1,'v','m')
  self.assertEqual(db.execute('SELECT state FROM post_sync_steps').fetchone()[0],'待恢复')
  db.execute("UPDATE post_sync_steps SET state='结果待核对'")
  db.execute("INSERT INTO publication_parts VALUES('post-change-1','图片','发送结果待核对')");db.commit()
  reconcile(db,1,'v','m')
  self.assertEqual(db.execute('SELECT state FROM post_sync_steps').fetchone()[0],'结果待核对');db.close()
