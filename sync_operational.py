import csv, hashlib, io, json
from pathlib import Path
from ledger import Ledger
l=Ledger(Path.cwd(),suffix='-运营',extra=True)
s=l.ensure()
src=json.load(open('operational-source-live.json',encoding='utf-8'))
assert src['errcode']==0 and not src['truncated_tip']
h,*rows=csv.reader(io.StringIO(src['content']))
entries={}
for n,r in enumerate(rows,2):
    r=(r+['']*len(h))[:len(h)]
    if not r[2].strip(): continue
    k='T'+hashlib.sha256(f'px927g:{n}'.encode()).hexdigest()[:16]
    progress='\n'.join(f'{a}：{b}' for a,b in zip(h[7:],r[7:]) if a and b.strip())
    entries[k]=(n,r,dict(zip(l.fields,[k,r[0],r[1],r[3],r[2],r[4],r[6],'',progress])))
assert entries
with l.db:
    l.db.execute('CREATE TABLE IF NOT EXISTS operational_sync(item_id TEXT PRIMARY KEY, source_row INTEGER, source_data TEXT, record_id TEXT)')
    l.db.executemany('INSERT OR IGNORE INTO operational_sync VALUES(?,?,?,NULL)',[(k,n,json.dumps(list(zip(h,r)),ensure_ascii=False)) for k,(n,r,v) in entries.items()])
print('Local:',len(entries),flush=True)
def read():
    v=l.call(['smartsheet','records','query','--docid',s['docid'],'--sql','SELECT *, RECORD_ID FROM `事项列表` LIMIT 200'])['values'][0]
    return (json.loads(v) if isinstance(v,str) else v)['rows']
ids=dict(zip(l.fields,'f28084 f6330e fdde40 fb2e10 fa514a f60a96 f88397 f9f0ee f18019'.split()))
seen={r.get('事项编号') for r in read()}
new=[{'values':{ids[f]:x for f,x in v.items() if x}} for k,(_,_,v) in entries.items() if k not in seen]
for i in range(0,len(new),8):
    l.command(['smartsheet','records','add'],{'docid':s['docid'],'sheet_title':s['sheet_title'],'key_type':'field_id','records':new[i:i+8]})
verified={}
for r in read():
    k=r.get('事项编号')
    if k in entries:
        assert k not in verified and all((r.get(f) or '')==v for f,v in entries[k][2].items()), k
        verified[k]=r['RECORD_ID']
assert verified.keys()==entries.keys(),len(verified)
with l.db:
    l.db.executemany('UPDATE operational_sync SET record_id=? WHERE item_id=?',[(v,k) for k,v in verified.items()])
print('Verified:',len(verified),'Added:',len(new))



