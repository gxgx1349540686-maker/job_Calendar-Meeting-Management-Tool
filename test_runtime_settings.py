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

 def test_custom_alias_drives_duration(self):
  from meeting_fields import default_duration
  from runtime_settings import settings
  cfg=settings();cfg['meetings']['decision']['aliases']=['自定义议事会'];cfg['meetings']['decision']['duration_minutes']=75
  with patch('runtime_settings.settings',return_value=cfg):
   self.assertEqual(default_duration('自定义议事会'),75)
 def test_unsupported_approval_chain_rejected(self):
  from runtime_settings import settings,validate
  cfg=settings();cfg['approval']['stages'].reverse()
  self.assertTrue(validate(cfg))
 def test_invalid_search_step_rejected(self):
  from runtime_settings import settings,validate
  cfg=settings();cfg['planning']['step_minutes']=0
  self.assertTrue(validate(cfg))
