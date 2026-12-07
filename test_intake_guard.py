import asyncio,json,sqlite3,unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock
from workflow import Workflow
from item_drafts import listing,save
class IntakeGuard(unittest.TestCase):
 def test_multiple_drafts_and_ambiguous_supplement(self):
  db=sqlite3.connect(':memory:')
  db.execute('CREATE TABLE item_intake(owner TEXT PRIMARY KEY,payload TEXT)')
  db.execute('INSERT INTO item_intake VALUES(?,?)',('u',json.dumps({'事项内容':'原事项'})))
  w=SimpleNamespace(db=db,extract=AsyncMock(return_value={'事项内容':'另一事项'}))
  asyncio.run(Workflow.intake(w,'u','新增事项 another','m',[]))
  drafts=listing(db,'u');self.assertEqual(len(drafts),2)
  self.assertEqual(len(listing(db,'other')),0)
  w.extract=AsyncMock(return_value={'草稿编号':None})
  answer=asyncio.run(Workflow.intake(w,'u','补充事项 修改负责人','m2',[]))
  self.assertIn('请说明',answer);self.assertEqual(listing(db,'u'),drafts)
  key=drafts[1]['草稿编号']
  w.extract=AsyncMock(side_effect=[{'草稿编号':key},{'事项内容':'另一事项更新'}])
  asyncio.run(Workflow.intake(w,'u','补充事项 another','m3',[]))
  updated=listing(db,'u')
  self.assertEqual(updated[0],drafts[0]);self.assertEqual(updated[1]['内容']['事项内容'],'另一事项更新')
  self.assertEqual(updated[1]['版本'],2)
  with self.assertRaises(ValueError):save(db,'u',key,{},1,'stale')
  db.close()
