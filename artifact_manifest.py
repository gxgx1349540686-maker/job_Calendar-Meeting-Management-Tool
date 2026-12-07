"""Semantic contents of a rendered artifact, separate from business records."""
def schedule_elements(state,settings):
    meetings=dict(state.get('meetings',[]));hidden=set(settings.get('隐藏例外会议',[]));elements=[]
    for row in state.get('rows',[]):
        key=row['id'];meeting=meetings.get(key,{})
        for kind,text in [('会议标题',row['title']),('时间',row['start']+'—'+row['end']),('地点',row.get('room') or '待确认')]:
            elements.append({'元素':key+':'+kind,'类型':kind,'会议编号':key,'会议名称':row['title'],'文字':text})
        if meeting.get('本次授权') and key not in hidden:
            elements.append({'元素':key+':例外说明','类型':'例外说明','会议编号':key,'会议名称':row['title'],'文字':'本次例外：'+str(meeting['本次授权'])})
    return elements
