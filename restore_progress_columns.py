import json
from pathlib import Path
from ledger import Ledger
from operations_digest import read
l=Ledger(Path.cwd(),suffix='-运营',extra=True)
s=l.ensure()
base={'docid':s['docid'],'sheet_title':s['sheet_title']}
items={rid:json.loads(raw) for rid,raw in l.db.execute('select record_id,source_data from operational_sync')}
cols=list(dict.fromkeys(k for pairs in items.values() for k,v in pairs[7:] if k))
live=read(l)
assert items.keys() <= live.keys()
def fields():
 return {f['field_title']:f['field_id'] for f in l.command(['smartsheet','fields','list'],base)['fields']}
ids=fields()
for col in cols:
 if col not in ids:
  l.command(['smartsheet','fields','add'],{**base,'fields':[{'field_title':col,'field_type':'text'}]})
ids=fields()
updates=[]
for rid,pairs in items.items():
 values={ids[k]:v for k,v in pairs[7:] if k in cols and v and not live[rid].get(k)}
 if values: updates.append({'record_id':rid,'values':values})
for i in range(0,len(updates),8):
 l.command(['smartsheet','records','update'],{**base,'key_type':'field_id','records':updates[i:i+8]})
after=read(l)
assert all(after[rid].get(k)==v for rid,pairs in items.items() for k,v in pairs[7:] if k in cols and v and not live[rid].get(k))
print(len(cols),len(items),len(updates))
