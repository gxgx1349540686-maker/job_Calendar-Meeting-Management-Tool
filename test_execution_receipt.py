import sqlite3,unittest
from execution_receipt import completed
class ReceiptTests(unittest.TestCase):
 def test_no_success_from_text(self):
  db=sqlite3.connect(':memory:')
  db.execute('CREATE TABLE action_reviews(id INTEGER,state TEXT)')
  db.execute("INSERT INTO action_reviews VALUES(1,'待确认')")
  self.assertFalse(completed(db,'核对动作',{'编号':1},'失败或成功文本'))
  db.execute("UPDATE action_reviews SET state='已执行'")
  self.assertTrue(completed(db,'核对动作',{'编号':1},'回执'))
  self.assertFalse(completed(db,'其他',{},'已完成'))
  self.assertFalse(completed(db,'其他',{}, {'status':'completed'}))
  self.assertTrue(completed(db,'其他',{}, {'status':'completed','verified':True}))
  db.close()
