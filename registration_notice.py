"""Explicit administrator notice, independent of schedule publication or timer windows."""
import json
from datetime import date,timedelta
from scheduling_graph import ADMIN

def send(workflow,uid,mid,week,*,current=None):
 if uid!=ADMIN:return '发送会议提报通知需要管理员授权，本次未发送。'
 monday=date.fromisoformat(week)
 if monday.weekday():return '目标周日期无效，未发送。'
 db=workflow.db
 db.execute('CREATE TABLE IF NOT EXISTS registration_notice_receipts(source TEXT PRIMARY KEY,week TEXT,target TEXT,state TEXT,result TEXT)');db.commit()
 old=db.execute('SELECT state FROM registration_notice_receipts WHERE source=?',(mid,)).fetchone()
 if old:return '该条通知'+old[0]+'，未重复发送。'
 from meeting_group_timer import MEETING_GROUP
 from notice_template import render,record
 notice=render(week,current);text=notice.text
 with db:
  db.execute("INSERT INTO registration_notice_receipts VALUES(?,?,?,'发送结果待核对','')",(mid,week,MEETING_GROUP))
  record(db,'manual:'+mid,notice)
 response=workflow.ledgers['运营'].cli(['message','aibot','send','--json',json.dumps({'chat_id':MEETING_GROUP,'msg_type':'markdown','markdown':{'content':text}},ensure_ascii=False)])
 if response.get('success') is not True:return '提报通知未取得发送成功回执，结果待核对，未自动重发。'
 with db:db.execute("UPDATE registration_notice_receipts SET state='已发送',result=? WHERE source=?",('取得发送回执',mid))
 return '会议提报要求已发送到配置的会议群。'
