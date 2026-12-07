import json,sqlite3,unittest
from context_values import json_value
class Values(unittest.TestCase):
 def test_nested_rows_keep_fields(self):
  db=sqlite3.connect(':memory:');db.row_factory=sqlite3.Row;row=db.execute("SELECT '问题' AS question,3 AS version").fetchone()
  actual=json.loads(json.dumps(json_value({'pending':row,'rows':[row]})))
  self.assertEqual(actual['pending'],{'question':'问题','version':3});db.close()
