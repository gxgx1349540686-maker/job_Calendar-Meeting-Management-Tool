import json,tempfile,unittest,os,importlib.util
from pathlib import Path
from unittest.mock import patch
import app
class MigrationConfiguration(unittest.TestCase):
 def test_cli_identity_uses_project_credentials_and_preserves_proxy(self):
  with tempfile.TemporaryDirectory() as d,patch.object(app,'ROOT',Path(d)),patch.dict(os.environ,{'HTTPS_PROXY':'http://proxy.example','WECOM_CLI_CONFIG_DIR':'other-bot'},clear=True):
   (Path(d)/'wecom-auth').mkdir();(Path(d)/'wecom-auth/credentials.enc').write_bytes(b'isolated')
   app.configure_wecom_proxy();self.assertEqual(os.environ['WECOM_CLI_CONFIG_DIR'],str(Path(d)/'wecom-auth'));self.assertEqual(os.environ['HTTPS_PROXY'],'http://proxy.example');self.assertIn('openws.work.weixin.qq.com',os.environ['NO_PROXY'])
 def test_missing_project_credentials_preserve_existing_cli_setting(self):
  with tempfile.TemporaryDirectory() as d,patch.object(app,'ROOT',Path(d)),patch.dict(os.environ,{'WECOM_CLI_CONFIG_DIR':'explicit-existing'},clear=True):
   app.configure_wecom_proxy();self.assertEqual(os.environ['WECOM_CLI_CONFIG_DIR'],'explicit-existing')
 def module(self):
  p=Path(__file__).parent/'work/migration-20261201/package-files/scripts/relocate_paths.py';spec=importlib.util.spec_from_file_location('isolated_relocate',p);m=importlib.util.module_from_spec(spec);spec.loader.exec_module(m);return m
 def test_relocation_only_changes_file_values_not_identity_or_message_text(self):
  m=self.module();old='Z:\\old-agent';raw=json.dumps({'image':old+'\\outputs\\图.png','userid':'stable-platform-id','message':'原路径在 '+old+'\\outputs\\图.png','nested':[old+'\\work\\photo.jpg']},ensure_ascii=False)
  result=json.loads(m.transform(raw,[old]));self.assertEqual(result['image'],str(m.ROOT)+'/outputs/图.png');self.assertEqual(result['userid'],'stable-platform-id');self.assertEqual(result['message'],json.loads(raw)['message']);self.assertEqual(result['nested'],[str(m.ROOT)+'/work/photo.jpg'])
 def test_similar_folder_name_is_not_relocated(self):
  m=self.module();self.assertEqual(m.transform('Z:\\old-agent-backup\\a.png',['Z:\\old-agent']),'Z:\\old-agent-backup\\a.png')
if __name__=='__main__':unittest.main()
