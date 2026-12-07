"""Validate model candidates against unambiguous OCR column coordinates.

This does not infer meeting intent. Exact OCR titles and weekday headings
can verify a column; ambiguous layouts retain the original candidates.
"""
import copy
import re
from datetime import date, timedelta


def clean(text):
    return re.sub(r'\s+', '', str(text))


def normalize(parsed, ocr):
    result = copy.deepcopy(parsed)
    tokens = []
    for item in ocr or []:
        try:
            box, text, confidence = item
            if float(confidence) < 0.8:
                continue
            xs, ys = zip(*box)
            tokens.append((clean(text), (min(xs)+max(xs))/2, (min(ys)+max(ys))/2))
        except (ValueError, TypeError):
            continue
    headings = [(t, x, y) for t, x, y in tokens if re.fullmatch(r'(?:周|星期)[一二三四五六日天]', t)]
    if len(headings) < 2 or len({t for t, _, _ in headings}) != len(headings):
        return result
    headings.sort(key=lambda t: t[1])
    gaps = [b[1]-a[1] for a, b in zip(headings, headings[1:])]
    width = min(gaps)
    if width <= 0 or max(y for _, _, y in headings)-min(y for _, _, y in headings) > width/4:
        return result
    try:
        monday = date.fromisoformat(result.get('周一日期'))
        if monday.weekday():
            return result
    except (ValueError, TypeError):
        return result

    def column(x, y):
        if y <= max(h[2] for h in headings):
            return None
        name, center, _ = min(headings, key=lambda h: abs(h[1]-x))
        if abs(center-x) >= width/2:
            return None
        return '一二三四五六日'.index(name[-1].replace('天', '日'))

    checked = []
    for meeting in result.get('会议') or []:
        matches = {column(x, y) for t, x, y in tokens if t == clean(meeting.get('名称'))}
        matches.discard(None)
        if len(matches) != 1:
            continue
        index = next(iter(matches))
        day = (monday+timedelta(days=index)).isoformat()
        if meeting.get('日期') != day:
            checked.append({'名称': meeting.get('名称'), '模型日期': meeting.get('日期'), 'OCR列日期': day})
            meeting['日期'] = day
        meeting['星期'] = index

    clocks = [(int(t.replace('：', ':').split(':')[0]), y) for t, x, y in tokens
              if x < headings[0][1]-width/2 and re.fullmatch(r'(?:[01]?\d|2[0-3])[:：][0-5]\d', t.replace('：', ':'))]
    placeholders = []
    for text, x, y in tokens:
        if text not in ('待定', '暂定'):
            continue
        index = column(x, y)
        if index is None or not clocks:
            continue
        hour, _ = min(clocks, key=lambda pair: abs(pair[1]-y))
        part = '上午' if hour < 12 else ('下午' if hour >= 13 else '全天')
        placeholders.append({'日期': (monday+timedelta(days=index)).isoformat(), '名称': 'BU待定安排', '范围': part})
    existing = result.get('待定占用')
    if not isinstance(existing, list):
        existing = result['待定占用'] = []
    for item in placeholders:
        if not any(v.get('日期') == item['日期'] and v.get('范围') == item['范围'] for v in existing):
            existing.append(item)
    remaining = []
    resolved = []
    for issue in result.get('待核对') or []:
        generic = isinstance(issue, str) and re.search('待定|暂定', issue) and re.search('无会议名称|未提供名称|缺少名称|待定占位|待定标记|无.*起止时间', issue)
        day = re.search(r'(?:周|星期)([一二三四五六日天])', issue) if isinstance(issue, str) else None
        if generic and day and any(date.fromisoformat(p['日期']).weekday() == '一二三四五六日'.index(day[1].replace('天', '日')) for p in placeholders):
            resolved.append(issue)
        else:
            remaining.append(issue)
    result['待核对'] = remaining
    if checked:
        result['OCR列校验'] = checked
    if resolved:
        result['OCR已定位待定说明'] = resolved
    return result
