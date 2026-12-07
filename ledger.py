"""Conversation-driven single-row smart sheet test. No credential access."""
import json, os, re, shutil, sqlite3, subprocess, uuid
from pathlib import Path
from datetime import date
FIELDS=['事项编号','端口','事项类型','责任人','事项内容','截止日期','状态']
class LedgerError(Exception):
 def __init__(self,message,*,code=None):
  super().__init__(message);self.code=code
class Ledger:
 def __init__(self,root,call=None,title="事项跟进台账",suffix="",extra=False):
  self.root=Path(root);self.call=call or self.cli
  self.title=title;self.suffix=suffix;self.fields=FIELDS+([ "来源会议编号","最新进展"] if extra else [])
  self.db=sqlite3.connect(self.root/f'ledger{self.suffix}.db',check_same_thread=False)
  self.db.execute('CREATE TABLE IF NOT EXISTS drafts(uid TEXT PRIMARY KEY,payload TEXT,state TEXT)')
  self.db.execute('CREATE TABLE IF NOT EXISTS preview_owners(owner TEXT,draft_id TEXT,storage_key TEXT UNIQUE,PRIMARY KEY(owner,draft_id))')
 def cli(self,args):
  candidates=[os.environ.get('WECOM_CLI_EXE'),shutil.which('wecom-cli.exe')]
  if os.name=='nt' and os.environ.get('APPDATA'):
   scope=Path(os.environ['APPDATA'])/'npm/node_modules/@wecom/cli/node_modules/@wecom'
   candidates.extend(str(path) for path in sorted(scope.glob('cli-win32-*/bin/wecom-cli.exe')))
  if os.name!='nt':
   candidates.append(shutil.which('wecom-cli'))
  exe=next((path for path in candidates if path and Path(path).is_file()
            and Path(path).suffix.lower() not in ('.cmd','.bat')),None)
  if not exe:
   raise LedgerError('找不到企业微信 CLI。请安装官方 CLI，或将环境变量 WECOM_CLI_EXE 指向实际 wecom-cli.exe。')
  try:
   p=subprocess.run([exe,*args],capture_output=True,encoding='utf-8',timeout=60,shell=False)
   data=json.loads(p.stdout)
  except Exception:raise LedgerError('表格接口超时或返回无法解析；请核对授权与网络。')
  if p.returncode or data.get('errcode',0) or data.get('error'):
   code=data.get('errcode') or data.get('error',{}).get('code','unknown')
   operation=' '.join(args[:2] if args[0]=='doc' or args[1]=='create' else args[:3])
   if str(code)=='851008':
    help_text=data.get('help_message')
    link=re.search(r'https://work\.weixin\.qq\.com/ai/aiHelper/authorizationList\?[^\s)<>`]+',help_text) if isinstance(help_text,str) else None
    guide=('请机器人创建者在企业微信中打开[文档数据授权]('+link[0]+')。' if link
           else '请机器人创建者在企业微信工作台的智能机器人管理页授权文档数据。')
    raise LedgerError('企业微信文档数据未授权（851008，'+operation+'）。'+guide)
   if str(code)=='893101':
    raise LedgerError('企业微信接口连接失败（893101，'+operation+'）。请检查运行电脑的网络或 DNS。')
   detail=data.get('errmsg') or data.get('error',{}).get('message','')
   raise LedgerError('接口操作失败（'+operation+'），错误码：'+str(code)+'。'+str(detail),code=str(code))
  return data
 def command(self,parts,payload):return self.call([*parts,'--json',json.dumps(payload,ensure_ascii=False)])
 def ensure(self, create=False):
  path=self.root/f'ledger-state{self.suffix}.json'
  if path.exists():
   state=json.loads(path.read_text(encoding='utf-8'))
   if not state.get('docid'):raise LedgerError('上次建表结果不确定，请管理员按表名核对，禁止直接重建。')
   return state
  if self.suffix:
   if not create:
    raise LedgerError('尚未初始化台账，请先登记事项并确认写入。')
   path.write_text('{}',encoding='utf-8')
   try:
    result=self.command(['smartsheet','create'],{'name':self.title,'sheet_title':'事项列表','fields':[{'field_title':f,'field_type':'text'} for f in self.fields]})
   except LedgerError as exc:
    raise LedgerError(str(exc)+' 建表结果请先核对，程序已停止自动重试。') from exc
   if not result.get('docid'):
    raise LedgerError('建表结果不确定，请人工核对，禁止重复创建。')
   state={'docid':result['docid'],'url':result.get('url',''),'sheet_title':'事项列表'}
   path.write_text(json.dumps(state,ensure_ascii=False),encoding='utf-8')
   return state
  # Verify CLI availability/auth before marking a non-idempotent creation attempt.
  # A read-only search also prevents creating duplicate names.
  found=self.command(['doc','search'],{'keywords':[self.title],'search_scope':'title','doc_types':['smartsheet'],'limit':100})
  docs=[d for d in found.get('docs',[]) if d.get('doc_name')==self.title]
  if len(docs)>1:raise LedgerError('存在多份同名台账，请管理员确定唯一文档后配置 ledger-state.json。')
  if docs:
   state={'docid':docs[0]['docid'],'url':docs[0].get('url',''),'sheet_title':'事项列表'}
  else:
   path.write_text('{}',encoding='utf-8')
   result=self.command(['smartsheet','create'],{'name':self.title,'sheet_title':'事项列表','fields':[{'field_title':f,'field_type':'text'} for f in self.fields]})
   if not result.get('docid'):raise LedgerError('建表未返回文档ID，请人工核对，禁止重复创建。')
   state={'docid':result['docid'],'url':result.get('url',''),'sheet_title':'事项列表'}
  path.write_text(json.dumps(state,ensure_ascii=False),encoding='utf-8');return state
 def query(self,state,key):
  if not re.fullmatch(r'T[0-9a-f]{16}',key):raise LedgerError('无效事项编号')
  sql='SELECT *, RECORD_ID FROM `事项列表` WHERE `事项编号` = "'+key+'" LIMIT 2'
  result=self.call(['smartsheet','records','query','--docid',state['docid'],'--sql',sql])
  values=result.get('values')
  if not isinstance(values,list) or not values:raise LedgerError('无法验证写入结果：查询返回格式不符合预期。')
  try:
   result_set=json.loads(values[0]) if isinstance(values[0],str) else values[0]
  except ValueError as exc:
   raise LedgerError('无法验证写入结果：查询返回的 JSON 无效。') from exc
  if not isinstance(result_set,dict) or not isinstance(result_set.get('rows'),list):
   raise LedgerError('无法验证写入结果：查询未返回有效的记录列表。')
  return result_set['rows']
 def previews(self,owner):
  return [{'草稿编号':key,'内容':json.loads(raw),'状态':state} for key,raw,state in self.db.execute('SELECT p.draft_id,d.payload,d.state FROM preview_owners p JOIN drafts d ON d.uid=p.storage_key WHERE p.owner=?',(owner,))]
 def handle(self,uid,text,*,draft_id=None):
  if draft_id:
   storage=json.dumps([uid,draft_id],ensure_ascii=False)
   with self.db:self.db.execute('INSERT OR IGNORE INTO preview_owners VALUES(?,?,?)',(uid,draft_id,storage))
   uid=storage
  if text.strip()=='取消登记':
   row=self.db.execute('SELECT state FROM drafts WHERE uid=?',(uid,)).fetchone()
   if row and row[0]=='attempted':return '该次写入结果待核对，不能取消。请发送“确认登记”重新读回验证。'
   self.db.execute('DELETE FROM drafts WHERE uid=?',(uid,));self.db.commit();return '已取消待登记草稿。'
  if text.startswith('登记事项'):
   row=self.db.execute('SELECT state FROM drafts WHERE uid=?',(uid,)).fetchone()
   if row and row[0]=='attempted':return '已有写入结果待核对，请先发送“确认登记”。'
   if row:return '该版本已有待确认预览，未覆盖；请先取消旧预览再修改。'
   values={}
   for part in re.split('[\n；;]',text.replace('登记事项：','',1).replace('登记事项:','',1)):
    pair=re.split('[:：]',part,1)
    if len(pair)==2 and pair[0].strip() in self.fields:values[pair[0].strip()]=pair[1].strip()
   required=FIELDS[1:6];missing=[f for f in required if not values.get(f)]
   if missing:return '请重新发送完整登记内容，缺少：'+ '、'.join(missing)+'。每个字段单独一行，格式“字段：内容”，日期用YYYY-MM-DD。'
   try:date.fromisoformat(values['截止日期'])
   except ValueError:return '截止日期请使用YYYY-MM-DD，例如2026-11-10。'
   values={f:values.get(f,'') for f in self.fields if f not in ('事项编号','状态')};values.update({'事项编号':'T'+uuid.uuid4().hex[:16],'状态':'待跟进'})
   self.db.execute('INSERT OR REPLACE INTO drafts VALUES(?,?,?)',(uid,json.dumps(values,ensure_ascii=False),'draft'));self.db.commit()
   return '待写入'+self.title+'：\n'+'\n'.join(f+'：'+values[f] for f in FIELDS)+'\n回复“确认登记”写入，或“取消登记”。'
  if text.strip()!='确认登记':return None
  row=self.db.execute('SELECT payload,state FROM drafts WHERE uid=?',(uid,)).fetchone()
  if not row:return '没有待登记事项。请先发送“登记事项：”及完整字段。'
  values=json.loads(row[0]);state=self.ensure(create=True)
  sheets=self.command(['smartsheet','sheets','list'],{'docid':state['docid']})
  if not any(s.get('title')=='事项列表' for s in sheets.get('sheets',[])):raise LedgerError('目标表缺少“事项列表”子表，未写入。')
  fields=self.command(['smartsheet','fields','list'],{'docid':state['docid'],'sheet_title':'事项列表','limit':100})
  types={f['field_title']:f.get('field_type') for f in fields.get('fields',[])}
  if any(types.get(f)!='text' for f in self.fields):raise LedgerError('表字段缺失或类型不符合测试版文本列结构，未写入。')
  rows=self.query(state,values['事项编号'])
  if not rows and row[1]=='attempted':return '上次写入结果不确定且暂未查到，未重复写入。请管理员核对台账。'
  if not rows:
   self.db.execute('UPDATE drafts SET state=? WHERE uid=?',('attempted',uid));self.db.commit()
   self.command(['smartsheet','records','add'],{'docid':state['docid'],'sheet_title':'事项列表','records':[{'values':values}]})
   rows=self.query(state,values['事项编号'])
  if len(rows)!=1 or any((rows[0].get(k) or '')!=v for k,v in values.items()):raise LedgerError('未通过读回核对，请管理员检查台账；不会自动重复新增。')
  self.db.execute('DELETE FROM drafts WHERE uid=?',(uid,));self.db.commit()
  return '已新增一行并读回核对：'+values['事项编号']+'\n'+state.get('url','（接口未返回链接，请在企业微信文档中打开事项跟进台账）')
