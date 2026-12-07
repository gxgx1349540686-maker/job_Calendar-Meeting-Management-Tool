"""Independent template rendering and before/after message equivalence."""
import json,sqlite3,tempfile,types,unittest
from pathlib import Path
from string import Formatter
from datetime import date
from unittest.mock import patch
import message_templates as templates
ROOT=Path(__file__).resolve().parent;BEFORE=ROOT/'work/template-files-20261201/before'

def original(module):
    mod=types.ModuleType('original_'+module);mod.__file__=str(ROOT/(module+'.py'))
    exec(compile((BEFORE/(module+'.py')).read_text('utf-8-sig'),mod.__file__,'exec'),mod.__dict__)
    return mod

class MessageTemplates(unittest.TestCase):
 def test_all_file_entries_render_with_declared_fields(self):
    count=0
    for path in templates.DIRECTORY.glob('*.json'):
     for key,body in json.loads(path.read_text('utf-8')).items():
      values={field:'测试字段 {原文}\n第二行' for _,field,_,_ in Formatter().parse(body) if field}
      self.assertIsInstance(templates.render(path.stem+'.'+key,**values),str);count+=1
    self.assertGreater(count,200)
 def test_data_braces_are_not_reinterpreted(self):
    self.assertEqual(templates.render('late_submission_delivery.field_line',label='事项',value='{不执行}'), '事项：{不执行}')
 def test_missing_field_fails_before_sending(self):
    with self.assertRaises(ValueError):templates.render('late_submission_delivery.field_line',label='事项')
 def test_path_traversal_rejected(self):
    for name in ['../x.y','x../y','X.z','x.y.z']:
     with self.assertRaises(ValueError):templates.render(name)
 def test_changed_file_reloaded_without_restart(self):
    with tempfile.TemporaryDirectory(dir=ROOT/'work') as tmp,patch.object(templates,'DIRECTORY',Path(tmp)):
     path=Path(tmp)/'demo.json';path.write_text('{"body":"原文字"}','utf-8');self.assertEqual(templates.render('demo.body'),'原文字')
     path.write_text('{"body":"修改后的默认文字"}','utf-8');self.assertEqual(templates.render('demo.body'),'修改后的默认文字')
 def test_invalid_or_missing_template_does_not_silently_fallback(self):
    with tempfile.TemporaryDirectory(dir=ROOT/'work') as tmp,patch.object(templates,'DIRECTORY',Path(tmp)):
     path=Path(tmp)/'demo.json';path.write_text('{"body":"{value.__class__}"}','utf-8')
     with self.assertRaises(ValueError):templates.render('demo.body',value='x')
     with self.assertRaises(FileNotFoundError):templates.render('missing.body')
 def test_four_default_questions_preserve_fields_and_approved_wording(self):
    import collection_defaults
    old=original('collection_defaults')
    for topic in ['业务决策会','收缴会','人事会','中台运营会']:
     expected=old.question(topic,'2026-12-07')
     approved=json.loads((ROOT/'evaluation/桌面模板文案变更_20261201.json').read_text('utf-8'))['changes']
     for change in approved:
      if change['id'].startswith('collection_defaults.'):expected=expected.replace(change['before'],change['after'])
     self.assertEqual(collection_defaults.question(topic,'2026-12-07').encode(),expected.encode())
 def test_meeting_group_optional_sections_identical(self):
    import publication_bundle as current
    old=original('publication_bundle');formatting=json.loads((ROOT/'templates/group-message-format.json').read_text('utf-8'))
    for topics in [[],['议题甲','议题乙'],'单条议题']:
     meeting={'名称':'会议甲','负责人':'负责人甲','线上参会人':'线上乙','议题':topics,'已取消':True}
     state={'week':'2026-12-07','rows':[{'id':'a','date':'2026-12-08','title':'会议甲','start':'13:00','end':'14:00','room':'会议室','attendees':'甲、乙'}],'meetings':[['a',meeting]]}
     self.assertEqual(current.announcement(state,formatting).encode(),old.announcement(state,formatting).encode())
 def test_query_stages_and_missing_values_identical(self):
    import meeting_query_reply as current
    old=original('meeting_query_reply')
    for stage in ['草稿','待核对','待安排','已取消','迟报待最高管理员核对']:
     for complete in [True,False]:
      record={'名称':'测试会议','阶段':stage,'名称已确认':False,'负责人':'甲','日期':'2026-12-08','开始':'13:00','结束':'14:00','线上参会人':'乙','备注':'条件说明'} if complete else {'名称':'会议乙','阶段':stage}
      self.assertEqual(current.records_reply('2026-12-07',[record],admin=True),old.records_reply('2026-12-07',[record],admin=True))
 def test_operations_categories_do_not_drive_business_classification(self):
    import operations_automation as current
    old=original('operations_automation');db=sqlite3.connect(':memory:');self.addCleanup(db.close)
    db.executescript('CREATE TABLE operations_items(id TEXT,payload TEXT);CREATE TABLE operations_observations(day TEXT,payload TEXT);')
    baseline={}
    for n in range(15):
     row={'事项内容':'事项'+str(n),'责任人':'责任人','截止日期':'2026-12-01' if n%2 else '2026-12-20','状态':'进行中','_weeks':{'2026-11-30':'未填报'}};baseline[str(n)]=json.loads(json.dumps(row))
     if n%3==0:row['_weeks']['2026-11-30']='有进展'
     if n%5==0:row['状态']='已完成'
     db.execute('INSERT INTO operations_items VALUES(?,?)',(str(n),json.dumps(row)))
    for has_baseline in [False,True]:
     if has_baseline:db.execute('INSERT INTO operations_observations VALUES(?,?)',('2026-11-30',json.dumps(baseline)))
     for day,week in [(date(2026,12,4),None),(date(2026,12,7),date(2026,11,30))]:
      self.assertIn('共 12 条未完成，其中有进展 4 条，延期6条',current.digest(db,day,report_week=week))
 def test_review_compose_with_optional_issues_identical(self):
    import review_message_draft as current
    from test_review_delivery import FormalDelivery,WEEK
    fixture=FormalDelivery();self.addCleanup(fixture.doCleanups);workflow,state=fixture.fixture();old=original('review_message_draft')
    for issues in [[],['与BU时段重叠','参会人待核实']]:
     state['issues']=issues;workflow.db.execute('UPDATE schedule_runs SET payload=?',(json.dumps(state),))
     self.assertEqual(current.compose(workflow.db,WEEK,'revision-a'),old.compose(workflow.db,WEEK,'revision-a'))

if __name__=='__main__':unittest.main()
