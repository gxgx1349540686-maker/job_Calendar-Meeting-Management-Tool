"""Canonicalize field names and types at the meeting tool boundary."""
ALIASES={'参会人':'必选参会人','必须参会人':'必选参会人','名称':'会议名称','固定时间':'预期开会时间','时长分钟':'预计时长','拟用地点':'会议地点'}
FIELDS={'会议名称','预期开会时间','必选参会人','组织人','负责人','提报人','备注','预计时长','会议地点','排会约束'}
def normalize(values):
 if not isinstance(values,dict):return {}
 result={}
 for name,value in values.items():
  field=ALIASES.get(name,name)
  if field not in FIELDS or value is None:continue
  if field=='必选参会人' and isinstance(value,list):
   if not all(isinstance(v,str) and v.strip() for v in value):raise ValueError('参会人名单格式不完整，未保存错误名单')
   value='、'.join(dict.fromkeys(v.strip() for v in value))
  if field=='排会约束' and isinstance(value,list):value={'原始约束':value}
  if field=='预计时长' and (type(value) is int or (name=='时长分钟' and isinstance(value,str) and value.isdigit())):value=str(value)+'分钟'
  if not isinstance(value,str) and not (field=='排会约束' and isinstance(value,dict)):raise ValueError('会议字段'+field+'类型无效')
  if field not in result or name==field:result[field]=value
 return result
