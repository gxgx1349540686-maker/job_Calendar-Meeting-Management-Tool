import asyncio,os,sqlite3,unittest
from types import SimpleNamespace
from unittest.mock import patch
from agent_gateway import execute_action
from scheduling_graph import ADMIN
class Acceptance(unittest.TestCase):
 def test_all_writes_block_before_tool_access(self):
  db=sqlite3.connect(':memory:');w=SimpleNamespace(db=db)
  with patch.dict(os.environ,{'MEETING_ACCEPTANCE_MODE':'read_only'}):
   for tool in ('修改会议','取消会议','发布会议日程','确认整体排布','创建企业日程','修改日程展示'):
    reply=asyncio.run(execute_action(w,ADMIN,'m','执行',{'工具':tool},{'目标周':'2026-11-30'},None))
    self.assertIn('只读验收',reply[0])
  self.assertEqual(db.execute("SELECT COUNT(*) FROM sqlite_master WHERE type='table'").fetchone()[0],0);db.close()
