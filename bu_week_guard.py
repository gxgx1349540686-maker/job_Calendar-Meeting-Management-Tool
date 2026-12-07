"""Validate source dates from OCR; a requested week never rewrites evidence."""
import re
from datetime import date,timedelta

def strings(value):
 if isinstance(value,str):return [value]
 if isinstance(value,(list,tuple)):return [s for v in value for s in strings(v)]
 if isinstance(value,dict):return [s for v in value.values() for s in strings(v)]
 return []

def check(ocr,result,expected):
 target=date.fromisoformat(expected);claimed=result.get('周一日期')
 try:
  source=date.fromisoformat(claimed)
  if source.weekday():raise ValueError()
 except (ValueError,TypeError):return '未能核验BU材料的实际来源周，请提供日期标题；未录入本周。'
 if claimed!=expected:return 'BU材料周次不符：图片属于'+claimed+'当周，当前需要'+expected+'当周；未录入、未停止本周催询，也未据此开始排期。'
 texts=strings(ocr);all_text='\n'.join(texts);chosen=result.get('来源日期证据')
 selected=[]
 if isinstance(chosen,list):
  for entry in chosen:
   value=entry.get('图中文字') if isinstance(entry,dict) else entry
   if isinstance(value,str) and value in all_text:selected.append(value)
 evidence=selected or texts
 weeks=set()
 for s in evidence:
  for y,m,d in re.findall(r'(20\d{2})[-/.年](\d{1,2})[-/.月](\d{1,2})',s):
   try:day=date(int(y),int(m),int(d));weeks.add((day-timedelta(days=day.weekday())).isoformat())
   except ValueError:continue
  for m,d in re.findall(r'(?<!\d)(\d{1,2})月\s*(\d{1,2})日',s)+re.findall(r'(?<![\d/])(\d{1,2})/(\d{1,2})(?![/\d])',s):
   options=[]
   for year in (target.year-1,target.year,target.year+1):
    try:options.append(date(year,int(m),int(d)))
    except ValueError:pass
   if options:
    day=min(options,key=lambda day:abs((day-target).days));weeks.add((day-timedelta(days=day.weekday())).isoformat())
 if not weeks:return 'BU图片中缺少可核验的日期证据，请补充该图所属周或完整日期标题；未录入或开始排期。'
 if weeks!={expected}:return 'BU图片日期证据与目标周不一致或存在跨周信息，请核对来源日期；未将历史日期改成本周，未录入。'
 return None
