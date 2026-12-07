import asyncio,json,sqlite3,unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock
from meeting_field_contract import normalize
from multi_meetings import handle
from scheduling_graph import ADMIN
class Fields(unittest.TestCase):
 def test_aliases_lists_and_missing_values(self):
  self.assertEqual(normalize({'参会人':['示例成员006','审批人乙','示例成员006'],'负责人':None,'时长分钟':'90'}),{'必选参会人':'示例成员006、审批人乙','预计时长':'90分钟'})
  with self.assertRaises(ValueError):normalize({'参会人':['示例成员006',None]})
  self.assertEqual(normalize({'提报人':'审批人乙','提报人ID':'untrusted-account'}),{'提报人':'审批人乙'})
 def test_first_pass_fields_not_lost_by_second_model(self):
  db=sqlite3.connect(':memory:')
  w=SimpleNamespace(db=db,roles={ADMIN:['最高级审批员']},extract=AsyncMock(return_value={'意图':'会议提报','会议':[{'字段':{'会议名称':'测试收缴会','负责人':None}}]}))
  reply=asyncio.run(handle(w,ADMIN,'field-replay','下周需要开测试收缴会，参会人示例成员006、审批人乙',extracted_fields={'会议名称':'测试收缴会','参会人':['示例成员006','审批人乙']}))
  row=json.loads(db.execute('SELECT payload FROM meeting_drafts_v2').fetchone()[0])
  self.assertEqual(row['必选参会人'],'示例成员006、审批人乙');self.assertIn('预期开会时间',reply)
  asyncio.run(handle(w,ADMIN,'field-replay','重复请求',extracted_fields={'会议名称':'测试收缴会','参会人':['其他']}))
  self.assertEqual(db.execute('SELECT COUNT(*) FROM meeting_drafts_v2').fetchone()[0],1);db.close()
