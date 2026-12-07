import unittest
from unittest.mock import patch
import planning_engine
from runtime_settings import enabled,topic
class RuntimeConfigurationTests(unittest.TestCase):
 def test_background_disabled(self):
  self.assertFalse(enabled('calendar_sync'))
  self.assertFalse(enabled('external_dependency'))
 def test_public_meeting_name(self):
  self.assertEqual(topic('decision'),'议题讨论会')
 def test_all_attendees_conflict_scope(self):
  self.assertEqual(planning_engine.people('成员甲、成员乙'),{'成员甲','成员乙'})
 def test_priority_scope(self):
  with patch('planning_engine.section',return_value={'conflict_scope':'priority','priority_people':['成员甲']}):
   self.assertEqual(planning_engine.people('成员甲、成员乙'),{'成员甲'})
