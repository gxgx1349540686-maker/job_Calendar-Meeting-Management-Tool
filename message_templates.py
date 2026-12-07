"""Render external message text; business decisions and stored drafts stay in callers."""
from functools import lru_cache
import json,re
from pathlib import Path
from string import Formatter

DIRECTORY=Path(__file__).resolve().parent/'templates'/'messages'
_NAME=re.compile(r'[a-z][a-z0-9_]*\Z')

@lru_cache(maxsize=128)
def _read(path,modified,size):
    data=json.loads(Path(path).read_text('utf-8-sig'))
    if not isinstance(data,dict) or any(not isinstance(k,str) or not isinstance(v,str) for k,v in data.items()):
        raise ValueError('消息模板必须是名称与正文组成的JSON对象')
    return data

def render(identifier,**values):
    module,separator,key=identifier.partition('.')
    if not separator or not _NAME.fullmatch(module) or not _NAME.fullmatch(key):
        raise ValueError('无效的消息模板名称')
    path=DIRECTORY/(module+'.json');stat=path.stat()
    template=_read(str(path),stat.st_mtime_ns,stat.st_size)[key]
    for _,field,spec,conversion in Formatter().parse(template):
        if field is None:continue
        if not _NAME.fullmatch(field) or spec or conversion:
            raise ValueError('模板仅支持具名字段，不支持表达式或格式操作')
        if field not in values:raise ValueError('消息模板缺少字段：'+field)
        if not isinstance(values[field],str):raise TypeError('消息模板字段须由调用方转换为文字：'+field)
    return template.format_map(values)
