import tempfile,unittest,sqlite3
from ledger import Ledger
from item_drafts import save,finish,snapshot
class ParallelTests(unittest.TestCase):
 def test_independent_previews_and_cancel(self):
  with tempfile.TemporaryDirectory() as root:
   ledger=Ledger(root,lambda args:self.fail('no external calls'))
   text='登记事项：端口：运营\n事项类型：跟进\n责任人：甲\n事项内容：事项A\n截止日期：2026-12-01'
   self.assertIn('待写入',ledger.handle('u',text,draft_id='a'))
   self.assertIn('待写入',ledger.handle('u',text.replace('事项A','事项B'),draft_id='b'))
   self.assertEqual(len(ledger.previews('u')),2)
   self.assertEqual(ledger.previews('other'),[])
   ledger.handle('u','取消登记',draft_id='a')
   self.assertEqual(ledger.previews('u')[0]['草稿编号'],'b')
   self.assertIn('未覆盖',ledger.handle('u',text,draft_id='b'))
   ledger.db.close()
 def test_snapshot_keeps_versions(self):
  db=sqlite3.connect(':memory:')
  a=save(db,'a',None,{'来源会议编号':'m','事项内容':'A'},None,'1')
  b=save(db,'b',None,{'来源会议编号':'m','事项内容':'B'},None,'2')
  finish(db,'b',b,'待确认')
  old=snapshot(db,'m');self.assertEqual(len(old['事项']),2)
  finish(db,'a',a,'已取消')
  self.assertEqual(old['事项'][0]['状态'],'收集中')
  self.assertEqual(snapshot(db,'m')['事项'][0]['状态'],'已取消')
  db.close()
