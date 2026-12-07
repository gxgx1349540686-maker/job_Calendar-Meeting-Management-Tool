import unittest
from action_plan import validate
class PlanTests(unittest.TestCase):
 def test_dependencies_and_bounds(self):
  self.assertIsNone(validate([{'动作编号':'a'},{'动作编号':'b','依赖':['a']}]))
  self.assertIsNotNone(validate([{'动作编号':'a','依赖':['b']}]))
  self.assertIsNotNone(validate([{'动作编号':'a'},{'动作编号':'a'}]))
  self.assertIsNotNone(validate([{}]*13))
  self.assertIsNone(validate([{},{}]))
