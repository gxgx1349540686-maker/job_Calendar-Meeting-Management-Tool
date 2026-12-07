"""Collect natural-language meeting drafts; submission is controlled by code."""
import json
import re
import meeting_intake

REQUIRED = ('会议名称', '预期开会时间', '必选参会人')
FIELDS = REQUIRED + ('组织人', '备注', '预计时长', '会议地点')

async def handle(workflow, uid, mid, text):
    from multi_meetings import handle as collect
    return await collect(workflow,uid,mid,text)
