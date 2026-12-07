import sqlite3,unittest
from meeting_access import allowed
from scheduling_graph import ADMIN
class Access(unittest.TestCase):
 def test_separate_submission_scopes(self):
  db=sqlite3.connect(':memory:');db.execute('CREATE TABLE verified_contacts(name TEXT,userid TEXT)');db.execute("INSERT INTO verified_contacts VALUES('某人','u')")
  self.assertTrue(allowed(db,ADMIN));self.assertTrue(allowed(db,'u','agenda'));self.assertFalse(allowed(db,'u','meeting'))
  db.execute('CREATE TABLE meeting_reporters(userid TEXT PRIMARY KEY)');db.execute("INSERT INTO meeting_reporters VALUES('u')")
  self.assertTrue(allowed(db,'u'));self.assertFalse(allowed(db,'unknown','agenda'));db.close()
