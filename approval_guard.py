"""Conservative veto of unsafe approval candidates; not an intent classifier.

The model still interprets the request. Clear negative/conditional evidence can
prevent a proposed approval, never grant a new approval or rewrite user history.
"""
import re

def numbers(clause):
 values=[]
 for numeric,chinese,named in re.findall(r'第(?:(\d+)|([一二三四五六七八九十]))[项条]|(?:事项|核对项)(\d+)',clause):
  values.append(int(numeric or named) if numeric or named else '一二三四五六七八九十'.index(chinese)+1)
 return values

def constrain(text,decision,number=None):
 if decision!='通过':return decision,''
 clauses=[part for part in re.split(r'[,，;；。\n]',text) if part.strip()]
 scoped=any(numbers(c) for c in clauses)
 if number is not None and scoped:
  selected=[c for c in clauses if number in numbers(c)]
  if not selected:return '待定','本轮确认未明确包含此项，未扩大批准范围'
  material='；'.join(selected)
 else:material=text
 compact=re.sub(r'\s+','',material).strip('。！!，,；;')
 negative=r'不确认|不同意|不通过|不批准|不认可|暂不|先不|先别|还不能|不要(?:再|先)?(?:确认|同意|通过|发布)|未确认|还没(?:看|核实|确认)|尚未(?:看|核实|确认)|没看完'
 conditional=r'如果|若.{0,30}(?:再|才|则)|只要|前提|等.{0,30}(?:核实|确认|补齐|完成).{0,12}(?:后|再)|待.{0,25}(?:核实|补齐|完成)'
 acknowledgement=r'(?:已|确认)?收到|收悉|知悉|好的收到|先待定|待定'
 if re.search(negative,compact):return '待定','原文包含明确否定或暂停，未采用模型的通过候选'
 if re.search(conditional,compact):return '待定','原文含未决条件，未采用无条件通过候选'
 if re.fullmatch(acknowledgement,compact):return '待定','原文仅收悉或待定，不能视为审批通过'
 return decision,''
