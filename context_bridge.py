"""Fail-open lossless adapter: JSON semantics and business tools remain unchanged."""
import json,subprocess,shutil
from pathlib import Path
ROOT=Path(__file__).resolve().parent

def prepare(messages):
 node=shutil.which('node')
 if not node:return messages,{'mode':'fallback','reason':'node unavailable'}
 try:
  result=subprocess.run([node,str(ROOT/'context-manager'/'bridge.ts')],input=json.dumps({'messages':messages,'artifactRoot':str(ROOT/'work'/'context-artifacts')},ensure_ascii=False),capture_output=True,text=True,encoding='utf-8',timeout=3,shell=False)
  if result.returncode:raise ValueError('bridge process failed')
  output=json.loads(result.stdout)
  transformed=output.get('messages')
  if not isinstance(transformed,list) or len(transformed)!=len(messages):raise ValueError('invalid messages')
  for original,new in zip(messages,transformed):
   if original==new:continue
   if original.get('role')!='user' or {k:v for k,v in original.items() if k!='content'}!={k:v for k,v in new.items() if k!='content'}:raise ValueError('protected message modified')
   if json.loads(original['content'])!=json.loads(new['content']):raise ValueError('semantic mutation')
  return transformed,output['metrics']
 except (OSError,ValueError,subprocess.TimeoutExpired):return messages,{'mode':'fallback','reason':'bridge unavailable or invalid response'}

def read_artifact(ref,line_range,allowed_refs):
 if ref not in allowed_refs:raise PermissionError('artifact not authorized for this request')
 node=shutil.which('node')
 result=subprocess.run([node,str(ROOT/'context-manager'/'bridge.ts')],input=json.dumps({'operation':'read','artifactRoot':str(ROOT/'work'/'context-artifacts'),'ref':ref,'range':line_range}),capture_output=True,text=True,encoding='utf-8',timeout=3,shell=False)
 if result.returncode:raise ValueError('artifact read failed')
 return json.loads(result.stdout)['content']
