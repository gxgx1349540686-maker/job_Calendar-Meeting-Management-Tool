"""Render conflict instructions from the shared rulebook, without a second copy."""
from agent_capabilities import rules
def policy():
    book=rules()
    return '参会冲突处理流程：\n'+'\n'.join(str(v) for v in book['attendance'].values())+'\n'+'\n'.join(str(v) for v in book['approval'].values())
