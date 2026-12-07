import json,sqlite3,unittest
from task_context import assemble
class ContextTests(unittest.TestCase):
 def test_scope_multimodal_and_delivery(self):
  db=sqlite3.connect(':memory:');audit=sqlite3.connect(':memory:')
  audit.executescript('CREATE TABLE incoming_audit(message_id TEXT,sender TEXT,message_type TEXT,content TEXT,received_at TEXT);CREATE TABLE image_understanding(mid TEXT,content TEXT);CREATE TABLE reply_audit(id INTEGER,message_id TEXT,content TEXT,state TEXT,final INTEGER);')
  for i in range(8):audit.execute('INSERT INTO incoming_audit VALUES(?,?,?,?,?)',(str(i),'u','voice',json.dumps({'voice':{'content':str(i)}}),str(i)))
  audit.execute('INSERT INTO incoming_audit VALUES(?,?,?,?,?)',('secret','other','text','{}','9'))
  audit.execute('INSERT INTO image_understanding VALUES(?,?)',('2',json.dumps({'用途':'材料'})))
  audit.execute('INSERT INTO reply_audit VALUES(?,?,?,?,?)',(1,'2','failed','失败',1))
  context=assemble(db,audit,'u','7')
  self.assertEqual(len(context['消息']),8)
  self.assertEqual(context['消息'][2]['图片理解']['用途'],'材料')
  self.assertEqual(context['消息'][2]['回复及送达'][0][1],'失败')
  self.assertTrue(context['消息'][-1]['本轮'])
  self.assertNotIn('secret',str(context))
  db.close();audit.close()
 def test_missing_audit_is_explicit(self):
  db=sqlite3.connect(':memory:')
  self.assertIn('入站消息审计',assemble(db,db,'u','m')['缺失材料'])
  db.close()

class RecallTests(unittest.TestCase):
 def test_old_task_source_recalled_without_other_user(self):
  db=sqlite3.connect(':memory:');audit=sqlite3.connect(':memory:')
  db.execute('CREATE TABLE agent_jobs(id TEXT,owner TEXT,kind TEXT,payload TEXT,version INTEGER,state TEXT,result TEXT,source TEXT)')
  for owner in ('u','other'):
   db.execute('INSERT INTO agent_jobs VALUES(?,?,?,?,?,?,?,?)',(owner,owner,'会议',json.dumps({'会议名称':'收缴会'}),2,'已完成','回读成功',owner+'-old'))
  audit.execute('CREATE TABLE incoming_audit(message_id TEXT,sender TEXT,message_type TEXT,content TEXT,received_at TEXT)')
  audit.execute('INSERT INTO incoming_audit VALUES(?,?,?,?,?)',('u-old','u','text','{}','000'))
  for i in range(25):audit.execute('INSERT INTO incoming_audit VALUES(?,?,?,?,?)',(str(i),'u','text','{}',str(i).zfill(3)))
  result=assemble(db,audit,'u','24','收缴会完成了吗')
  self.assertEqual(result['候选任务'][0]['版本'],2)
  self.assertEqual(result['召回消息'][0]['消息编号'],'u-old')
  self.assertNotIn('other-old',str(result))
  self.assertFalse(result['候选任务'][0]['已确定关联'])
  db.close();audit.close()
