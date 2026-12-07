import json,tempfile,unittest
from pathlib import Path
from preflight import check
class PreflightTests(unittest.TestCase):
 def test_empty_deployment_rejected(self):
  with tempfile.TemporaryDirectory() as d:self.assertTrue(check(Path(d)))
 def test_configured_deployment(self):
  with tempfile.TemporaryDirectory() as d:
   root=Path(d)
   data={'config.local.json':dict.fromkeys(('bot_id','bot_secret','api_key','base_url','model'),'test'),'organization.local.json':{'admin_user_id':'user','meeting_group_id':'group'},'agent_rules.json':{}}
   data['config.local.json']['deployment_authorized']=True
   for name,value in data.items():(root/name).write_text(json.dumps(value),encoding='utf-8')
   self.assertEqual([],check(root))

 def test_historical_config_is_not_authorization(self):
  with tempfile.TemporaryDirectory() as d:
   root=Path(d)
   (root/'config.local.json').write_text('{}',encoding='utf-8')
   self.assertIn('deployment: explicit local authorization required',check(root))
