import json,unittest
from context_bridge import prepare,read_artifact
class BridgeTests(unittest.TestCase):
 def test_active_lossless_and_reread(self):
  messages=[{'role':'system','content':'keep'},{'role':'user','content':json.dumps({'授权':'否定','事项版本':3,'会议快照':{'a':'待确认'},'data':['x']*100},ensure_ascii=False,indent=2)}]
  result,metrics=prepare(messages)
  self.assertEqual(metrics['mode'],'active-lossless')
  self.assertLess(metrics['afterBytes'],metrics['beforeBytes'])
  self.assertEqual(result[0],messages[0]);self.assertEqual(json.loads(result[1]['content']),json.loads(messages[1]['content']))
  ref=metrics['originalRef'];self.assertEqual(json.loads(read_artifact(ref,[0,1],[ref])),messages)
  with self.assertRaises(PermissionError):read_artifact(ref,[0,1],[])
 def test_pairs_and_plain_text_preserved(self):
  messages=[{'role':'assistant','tool_calls':[{'id':'1'}]},{'role':'tool','tool_call_id':'1','content':'result'},{'role':'user','content':'原文确认条件'}]
  result,_=prepare(messages);self.assertEqual(result,messages)
