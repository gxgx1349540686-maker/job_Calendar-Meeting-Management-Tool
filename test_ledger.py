import tempfile,unittest,json
from ledger import Ledger,FIELDS,LedgerError
class TestLedger(unittest.TestCase):
 def test_dialogue_and_dedup(self):
  with tempfile.TemporaryDirectory() as d:
   rows=[];adds=[]
   def call(args):
    data=json.loads(args[-1]) if '--json' in args else {}
    if args[:2]==['doc','search']:return {'docs':[]}
    if args[:2]==['smartsheet','create']:return {'docid':'s3_test','url':'https://example.org'}
    if args[1:3]==['sheets','list']:return {'sheets':[{'title':'事项列表'}]}
    if args[1:3]==['fields','list']:return {'fields':[{'field_title':f,'field_type':'text'} for f in FIELDS]}
    if args[1:3]==['records','query']:return {'values':[json.dumps({'rows':rows})]}
    if args[1:3]==['records','add']:
     adds.append(data);rows.append(data['records'][0]['values']);return {}
    raise AssertionError(args)
   l=Ledger(d,call)
   self.assertIn('没有待登记',l.handle('b','确认登记'))
   self.assertIn('待写入',l.handle('a','登记事项：\n端口：运营\n事项类型：示例项目事项\n责任人：管理员甲\n事项内容：收缴40000元\n截止日期：2026-11-10'))
   self.assertIn('已新增一行并读回核对',l.handle('a','确认登记'))
   self.assertIn('没有待登记',l.handle('a','确认登记'));self.assertEqual(len(adds),1)
   l.db.close()
 def test_missing(self):
  with tempfile.TemporaryDirectory() as d:
   l=Ledger(d,lambda a: self.fail('must not call API'))
   self.assertIn('缺少',l.handle('a','登记事项：端口：运营'));l.db.close()
if __name__=='__main__':unittest.main()
