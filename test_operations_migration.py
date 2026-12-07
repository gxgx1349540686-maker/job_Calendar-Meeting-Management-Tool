"""Actual migration coordinator and CLI adapter, against a deterministic local service."""
import asyncio,copy,json,sqlite3,tempfile,unittest
from pathlib import Path
from datetime import date,datetime
from types import SimpleNamespace as N
from unittest.mock import AsyncMock
import operations_migration as migration
from smartsheet_migration import CLIBackend,semantic,UnsupportedLayout
from scheduling_graph import ADMIN
from meeting_policy import TZ

class MemoryCLI:
 def __init__(self,count=42):
  self.calls=[];self.created=0;self.unknown=None
  fields=[{'field_title':n,'field_type':'text','field_id':'old-field-'+str(i)} for i,n in enumerate(['事项编号','事项内容','9月1日进展','11月23日进展'])]
  rows=[{'事项编号':'T'+str(i),'事项内容':'工作'+str(i),'9月1日进展':'旧进展','11月23日进展':'本周进展'} for i in range(count)]
  view={'view_id':'old-view','view_title':'默认视图','view_type':'grid','property':{'auto_sort':False,'frozen_field_count':0,'field_visibility':{f['field_title']:True for f in fields},'filter_spec':{'conjunction':'CONJUNCTION_UNKNOWN'},'group_spec':{},'sort_spec':{}}}
  self.docs={'old':{'name':'中台运营事项跟进','sheets':[{'id':'old-sheet','title':'事项列表','type':'smartsheet','fields':fields,'views':[view],'charts':[],'rows':rows,'ids':['old-row-'+str(i) for i in range(count)]},{'id':'old-dash','title':'仪表盘1','type':'dashboard','fields':[],'views':[],'charts':[],'rows':[],'ids':[]}]}}
 def sheet(self,docid,title):return next(s for s in self.docs[docid]['sheets'] if s['title']==title)
 def command(self,parts,p):
  self.calls.append((tuple(parts),copy.deepcopy(p)))
  if self.unknown==tuple(parts):raise TimeoutError('injected unknown external result')
  if parts==['smartsheet','get']:
   d=self.docs[p['docid']];return {'name':d['name'],'sheets':[{'sheet_id':s['id'],'title':s['title'],'type':s['type']} for s in d['sheets']]}
  if parts==['smartsheet','create']:
   self.created+=1;key='new-'+str(self.created);fields=[dict(f,field_id=key+'-field-'+str(i)) for i,f in enumerate(p['fields'])]
   self.docs[key]={'name':p['name'],'sheets':[{'id':key+'-sheet','title':p['sheet_title'],'type':'smartsheet','fields':fields,'views':[{'view_id':key+'-view','view_title':'默认视图','view_type':'grid','property':{}}],'charts':[],'rows':[],'ids':[]}]};return {'docid':key,'url':'https://example.test/'+key}
  if parts==['smartsheet','sheets','add']:
   self.docs[p['docid']]['sheets'].append({'id':p['docid']+'-dash','title':p['sheet_title'],'type':p['sheet_type'],'fields':p.get('fields',[]),'views':[],'charts':[],'rows':[],'ids':[]});return {'errcode':0}
  if parts==['doc','members','update']:return {'errcode':0}
  if parts==['doc','names','update']:self.docs[p['docid']]['name']=p['new_name'];return {'errcode':0}
  s=self.sheet(p['docid'],p['sheet_title']);resource=parts[1];op=parts[2]
  if op=='list':
   if resource=='records':values=[{'record_id':rid,'values':{k:[{'type':'text','text':v}] if v else [] for k,v in r.items()}} for rid,r in zip(s['ids'],s['rows'])]
   else:values=copy.deepcopy(s[resource])
   start=int(p.get('cursor',p.get('start',0)));end=start+p['limit'];return {resource:values[start:end],'has_more':end<len(values),'next_cursor':str(end) if end<len(values) else '','total':len(values)}
  if resource=='records':
   for r in p['records']:
    if op=='add':s['rows'].append(copy.deepcopy(r['values']));s['ids'].append('row-'+str(len(s['ids'])))
    elif op=='update':s['rows'][s['ids'].index(r['record_id'])]=copy.deepcopy(r['values'])
    elif op=='delete':index=s['ids'].index(r['record_id']);s['ids'].pop(index);s['rows'].pop(index)
   return {'errcode':0}
  if resource=='views':
   for v in p['views']:
    if op=='update':
     assert 'view_type' not in v,'real service rejects immutable view_type in update'
     s['views'][0].update(copy.deepcopy(v))
    else:s['views'].append(dict(v,view_id='added-'+str(len(s['views']))))
   return {'errcode':0}
  if resource=='charts':s['charts'].extend(copy.deepcopy(p['charts']));return {'errcode':0}
  raise AssertionError(parts)

class MigrationTests(unittest.TestCase):
 def fixture(self,count=42):
  tmp=tempfile.TemporaryDirectory();self.addCleanup(tmp.cleanup);root=Path(tmp.name);db=sqlite3.connect(':memory:');self.addCleanup(db.close)
  (root/'ledger-state-test.json').write_text(json.dumps({'docid':'old','sheet_title':'事项列表'}),'utf-8');service=MemoryCLI(count)
  ledger=N(root=root,suffix='-test',title='中台运营事项跟进',command=service.command,ensure=lambda:json.loads((root/'ledger-state-test.json').read_text('utf-8-sig')))
  return N(db=db,ledgers={'运营':ledger}),service,root
 def prepare(self,w):return migration.prepare(w,'2026-11-27',date(2026,11,30))
 def test_real_adapter_reads_all_pages_and_preserves_record_values(self):
  w,s,_=self.fixture(205);snapshot=CLIBackend(w.ledgers['运营']).snapshot('old');self.assertEqual(len(snapshot['sheets'][0]['rows']),205)
  pages=[p for op,p in s.calls if op==('smartsheet','records','list')];self.assertEqual([p.get('cursor') for p in pages],[None,'100','200'])
 def test_native_create_and_batch_migrate_before_manual_format_review(self):
  w,s,root=self.fixture();self.assertEqual(self.prepare(w),'待格式权限核对');self.assertEqual(s.created,1);self.assertEqual(w.ledgers['运营'].ensure()['docid'],'old')
  new=s.docs['new-1'];self.assertEqual(len(new['sheets'][0]['rows']),42);self.assertEqual(len(new['sheets'][0]['fields']),4);self.assertEqual(new['sheets'][1]['type'],'dashboard')
  self.assertTrue(all(r['9月1日进展']=='' and r['11月23日进展']=='本周进展' for r in new['sheets'][0]['rows']))
  self.assertFalse(new['sheets'][0]['views'][0]['property']['field_visibility']['9月1日进展'])
  archived=json.loads(w.db.execute('SELECT payload FROM operations_migration_archive').fetchone()[0]);self.assertEqual(archived['sheets'][0]['rows'][0]['9月1日进展'],'旧进展')
  self.assertEqual([len(p['records']) for op,p in s.calls if op==('smartsheet','records','add')],[20,20,2])
  self.assertFalse(any(op==('smartsheet','records','delete') for op,p in s.calls))
 def test_repeated_prepare_and_next_week_do_not_create_extra_tables(self):
  w,s,_=self.fixture();self.prepare(w);self.prepare(w);self.assertIn('未重复创建',migration.prepare(w,'2026-12-04',date(2026,12,4)));self.assertEqual(s.created,1)
 def test_unknown_creation_is_not_repeated(self):
  w,s,_=self.fixture();s.unknown=('smartsheet','create')
  with self.assertRaises(TimeoutError):self.prepare(w)
  self.prepare(w);self.assertEqual(sum(op==('smartsheet','create') for op,p in s.calls),1);self.assertEqual(w.ledgers['运营'].ensure()['docid'],'old')
 def test_unknown_batch_stops_refresh_and_does_not_duplicate_rows(self):
  w,s,_=self.fixture();s.unknown=('smartsheet','records','add')
  with self.assertRaises(TimeoutError):self.prepare(w)
  s.unknown=None;self.assertIn('未知操作',migration.refresh(w,'2026-11-27',date(2026,11,30)));self.assertEqual(s.created,1)
 def test_format_and_permissions_are_separate_gates(self):
  w,s,_=self.fixture();self.prepare(w);migration.switch(w,'2026-11-27',format_ok=True,commit=False);self.assertEqual(w.ledgers['运营'].ensure()['docid'],'old')
  self.assertIn('仍需',migration.switch(w,'2026-11-27'));self.assertEqual(w.ledgers['运营'].ensure()['docid'],'old')
  answer=migration.switch(w,'2026-11-27',permissions_ok=True);self.assertIn('尚未删除',answer);self.assertEqual(w.ledgers['运营'].ensure()['docid'],'new-1')
  self.assertEqual(s.docs['old']['name'],'中台运营事项跟进-待清理-2026-11-27');self.assertEqual(s.docs['new-1']['name'],'中台运营事项跟进')
 def test_changed_source_rejects_stale_cutover(self):
  w,s,_=self.fixture();self.prepare(w);s.docs['old']['sheets'][0]['rows'][0]['事项内容']='新内容'
  self.assertIn('原表资料已变化',migration.switch(w,'2026-11-27',format_ok=True,permissions_ok=True));self.assertEqual(w.ledgers['运营'].ensure()['docid'],'old')
 def test_refresh_uses_same_staging_table_and_stable_business_ids(self):
  w,s,_=self.fixture();self.prepare(w);before_ids=list(s.docs['new-1']['sheets'][0]['ids']);s.docs['old']['sheets'][0]['rows'][0]['事项内容']='新内容'
  migration.refresh(w,'2026-11-27',date(2026,11,30));self.assertEqual(s.created,1);self.assertEqual(s.docs['new-1']['sheets'][0]['ids'],before_ids);self.assertEqual(s.docs['new-1']['sheets'][0]['rows'][0]['事项内容'],'新内容')
 def test_mismatch_in_new_table_prevents_cutover(self):
  w,s,_=self.fixture();self.prepare(w);s.docs['new-1']['sheets'][0]['rows'][0]['事项内容']='错误内容'
  self.assertIn('新表内容或配置已变化',migration.switch(w,'2026-11-27',format_ok=True,permissions_ok=True));self.assertEqual(w.ledgers['运营'].ensure()['docid'],'old')
 def test_complex_fields_fail_before_creation(self):
  w,s,_=self.fixture();s.docs['old']['sheets'][0]['fields'][0]['field_type']='formula'
  with self.assertRaises(UnsupportedLayout):self.prepare(w)
  self.assertEqual(s.created,0)
 def test_missing_business_id_fails_before_creation(self):
  w,s,_=self.fixture();s.docs['old']['sheets'][0]['rows'][0]['事项编号']=''
  with self.assertRaises(ValueError):self.prepare(w)
  self.assertEqual(s.created,0)
 def test_cleanup_gate_and_explicit_administrator_provenance(self):
  w,s,_=self.fixture();self.prepare(w);migration.switch(w,'2026-11-27',format_ok=True,permissions_ok=True)
  self.assertIn('未重复创建',migration.prepare(w,'2026-12-04',date(2026,12,4)))
  self.assertIn('仅接受管理员',migration.confirm_cleanup(w,'other','2026-11-27','m','已删除旧表'))
  reply=migration.confirm_cleanup(w,ADMIN,'2026-11-27','m','已在客户端删除旧表');self.assertIn('不是CLI删除回执',reply)
  review=json.loads(w.db.execute('SELECT review FROM operations_migrations').fetchone()[0]);self.assertEqual(review['cleanup']['source'],'管理员人工完成反馈')
 def test_rename_unknown_does_not_switch_or_repeat(self):
  w,s,_=self.fixture();self.prepare(w);s.unknown=('doc','names','update')
  with self.assertRaises(TimeoutError):migration.switch(w,'2026-11-27',format_ok=True,permissions_ok=True)
  self.assertEqual(w.ledgers['运营'].ensure()['docid'],'old');self.assertIn('尚未通过',migration.switch(w,'2026-11-27',format_ok=True,permissions_ok=True))
 def test_read_pagination_cannot_repeat_cursor(self):
  w,s,_=self.fixture();b=CLIBackend(w.ledgers['运营']);original=s.command
  def bad(parts,p):return {'records':[{'record_id':'x','values':{}}],'has_more':True,'next_cursor':'same'} if parts==['smartsheet','records','list'] else original(parts,p)
  w.ledgers['运营'].command=bad
  with self.assertRaisesRegex(ValueError,'分页未前进'):b.snapshot('old')
 def test_successful_empty_dashboard_may_omit_repeated_list(self):
  w,s,_=self.fixture();original=s.command
  w.ledgers['运营'].command=lambda parts,p:{'errcode':0} if parts==['smartsheet','charts','list'] else original(parts,p)
  self.assertEqual(CLIBackend(w.ledgers['运营']).snapshot('old')['sheets'][1]['charts'],[])
 def test_rejected_immutable_view_parameter_resumes_existing_table_only(self):
  w,s,_=self.fixture();self.prepare(w);count=len(s.docs['new-1']['sheets'][0]['rows'])
  s.docs['new-1']['sheets'][0]['views'][0]['property']={}
  w.db.execute("DELETE FROM operations_migration_effects WHERE step LIKE 'view:%'")
  w.db.execute("INSERT INTO operations_migration_effects VALUES('2026-11-27','view:事项列表:0','结果待核对','')")
  w.db.execute("UPDATE operations_migrations SET stage='迁移结果待核对',detail='错误码640027：不可修改view_type'");w.db.commit()
  migration.resume(w,'2026-11-27');self.assertEqual(s.created,1);self.assertEqual(len(s.docs['new-1']['sheets'][0]['rows']),count)
  self.assertEqual(w.db.execute('SELECT stage FROM operations_migrations').fetchone()[0],'待格式权限核对')
 def test_business_cell_equal_to_field_id_is_not_remapped(self):
  w,s,_=self.fixture();s.docs['old']['sheets'][0]['rows'][0]['事项内容']='old-field-1';self.prepare(w);self.assertEqual(s.docs['new-1']['sheets'][0]['rows'][0]['事项内容'],'old-field-1')
 def test_scheduled_migration_notifies_administrator_once(self):
  w,s,_=self.fixture();bot=N(send_message=AsyncMock(return_value={'errcode':0}));t=datetime(2026,11,30,3,tzinfo=TZ)
  from operations_automation import initialize
  initialize(w.db);asyncio.run(migration.tick(w,bot,t));asyncio.run(migration.tick(w,bot,t));self.assertEqual(s.created,1);self.assertEqual(bot.send_message.await_count,1)
 def test_partial_review_then_explicit_cutover_routes_to_same_migration(self):
  w,s,_=self.fixture();self.prepare(w)
  w.extract=AsyncMock(return_value={'相关':True,'格式已核对':True})
  asyncio.run(migration.handle(w,ADMIN,'format','新表格式已经核对一致'))
  self.assertEqual(w.ledgers['运营'].ensure()['docid'],'old')
  w.extract=AsyncMock(return_value={'相关':True,'权限已核对':True,'切换':True})
  answer=asyncio.run(migration.handle(w,ADMIN,'switch','新表权限已核对一致，切换使用新表'))
  self.assertEqual(w.ledgers['运营'].ensure()['docid'],'new-1');self.assertIn('尚未删除',answer)
  self.assertEqual(asyncio.run(migration.handle(w,ADMIN,'switch','新表权限已核对一致，切换使用新表')),answer)
 def test_negative_cleanup_cannot_release_weekly_creation_gate(self):
  w,s,_=self.fixture();self.prepare(w);migration.switch(w,'2026-11-27',format_ok=True,permissions_ok=True)
  w.extract=AsyncMock(return_value={'相关':True,'已删除旧表':True})
  reply=asyncio.run(migration.handle(w,ADMIN,'negative','旧表没有删除完成'))
  self.assertIn('当前不切换',reply);self.assertEqual(w.db.execute('SELECT stage FROM operations_migrations').fetchone()[0],'已切换待清理旧表')
