"""Human-readable meeting query replies; never alter business data or versions."""
from message_templates import render as _message
from datetime import date

def day_text(value):
 try:
  day=date.fromisoformat(str(value))
  return _message('meeting_query_reply.day_text_01', p0=f'{day.month}', p1=f'{day.day}', p2='一二三四五六日'[day.weekday()])
 except (ValueError,TypeError):return str(value or '')

def when(record):
 if record.get('日期'):
  time=day_text(record['日期'])
  if record.get('开始'):time+=str(record['开始'])
  if record.get('结束'):time+='—'+str(record['结束'])
  return time
 raw=str(record.get('时间') or '').strip()
 if not raw or raw in ('待定','待确认'):return ''
 parts=raw.split(' ',1)
 try:date.fromisoformat(parts[0])
 except ValueError:return raw
 return day_text(parts[0])+(' '+parts[1] if len(parts)>1 else '')

def record_lines(record,*,admin=False):
 name=record.get('名称') or _message('common.unnamed_meeting')
 timing=when(record)
 people=record.get('参会人');owner=record.get('负责人');place=record.get('地点')
 if isinstance(people,list):people='、'.join(str(p) for p in people)
 fields_text=[_message('meeting_query_reply.record_lines_01', p0=str(name)),_message('meeting_query_reply.record_lines_02', p0=timing or _message('common.incomplete')),_message('meeting_query_reply.record_lines_03', p0=str(people or _message('common.incomplete'))),_message('meeting_query_reply.record_lines_04', p0=str(owner or _message('common.pending')))]
 if place:fields_text.append(_message('meeting_query_reply.record_lines_05', p0=str(place)))
 fields_text.append(_message('meeting_query_reply.record_lines_07', p0=_message('common.published') if record.get('_formal') else _message('meeting_query_reply.record_lines_06') if not timing or not people else _message('common.draft_unpublished')))
 if not record.get('_formal') and record.get('阶段') in ('待管理员核对','待核对'):
  fields_text[-1]=_message('meeting_query_reply.record_lines_08', p0=_message('common.missing_core') if not timing or not people else '')
 if not record.get('_formal') and record.get('阶段') in ('待安排','预排期输入，待管理员核对','已提报，待排会','已审批，待排会'):
  fields_text[-1]=_message('meeting_query_reply.record_lines_11', p0=_message('meeting_query_reply.record_lines_09') if record.get('日期') else _message('meeting_query_reply.record_lines_10'))
 if record.get('阶段') in ('已取消','已撤回'):fields_text[-1]=_message('meeting_query_reply.record_lines_12')
 if record.get('排期处理说明'):fields_text.append(_message('meeting_query_reply.record_lines_13', p0=record['排期处理说明']))
 if not record.get('_formal') and '迟报' in str(record.get('阶段') or ''):
  fields_text[-1]=_message('meeting_query_reply.record_lines_14')
 checked=record.get('名称已确认')
 if checked is True:fields_text.append(_message('meeting_query_reply.record_lines_15'))
 elif checked is False:fields_text.append(_message('meeting_query_reply.record_lines_16'))
 if admin and '迟报' in str(record.get('阶段') or ''):fields_text.append(_message('meeting_query_reply.record_lines_18', p0=_message('meeting_query_reply.record_lines_17') if '迟报' in str(record['阶段']) else _message('common.waiting_admin')))
 changes=record.get('已登记待同步修改')
 if changes:
  fields={'名称':'名称','固定时间':'时间','时长分钟':'时长','必须参会人':'参会人','拟用地点':'地点','负责人':'负责人','备注':'备注','排会约束':'排期要求','议题':'议题','已取消':'取消状态'}
  fields_text.append(_message('meeting_query_reply.record_lines_19', p0='、'.join(dict.fromkeys((fields.get(k, _message('common.meeting_information')) for k in changes)))))
 elif record.get('同步说明'):fields_text.append(_message('meeting_query_reply.record_lines_20', p0=str(record['同步说明'])))
 if record.get('线上参会人'):fields_text.append(_message('meeting_query_reply.record_lines_21', p0=str(record['线上参会人'])))
 if record.get('备注'):fields_text.append(_message('meeting_query_reply.record_lines_22', p0=str(record['备注'])))
 return fields_text

def records_reply(week,records,*,published=False,dirty=False,admin=False):
 try:
  monday=date.fromisoformat(week);label=_message('meeting_query_reply.records_reply_01', p0=f'{monday.year}', p1=f'{monday.month}', p2=f'{monday.day}')
 except ValueError:label=str(week)+_message('common.week_suffix')
 if not records:return _message('meeting_query_reply.records_reply_02', p0=label)
 header=[_message('meeting_query_reply.records_reply_03', p0=label),_message('meeting_query_reply.records_reply_04', p0=f'{len(records)}'),_message('meeting_query_reply.records_reply_06', p0=_message('meeting_query_reply.records_reply_05') if published else _message('common.unpublished'))]
 if dirty:header.append(_message('meeting_query_reply.records_reply_07'))
 lines=['\n'.join(header)]
 for index,record in enumerate(records,1):
  lines.append('\n'.join(record_lines(record,admin=admin)))
 return '\n\n'.join(lines)

def meeting_reply(facts,*,admin=False):
 published=str(facts.get('展示状态','')).startswith('正式已公布')
 records=[{**r,'_formal':published} for r in facts['会议']]+[dict(r) for r in facts['其他未发布会议']]
 return records_reply(facts['目标周'],records,published=published,dirty=facts.get('资料待同步',False),admin=admin)
