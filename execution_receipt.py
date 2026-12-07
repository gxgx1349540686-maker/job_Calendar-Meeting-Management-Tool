"""Completion is determined by trusted receipts, never by nonempty text."""
def completed(db,kind,payload,result):
 if kind=='核对动作':
  row=db.execute('SELECT state FROM action_reviews WHERE id=?',(payload.get('编号'),)).fetchone()
  return bool(row and row[0]=='已执行')
 return isinstance(result,dict) and result.get('status')=='completed' and result.get('verified') is True

def display(result):
 if isinstance(result,dict):
  import json
  return json.dumps(result,ensure_ascii=False)
 return str(result or '任务尚未产生工具回执。')
