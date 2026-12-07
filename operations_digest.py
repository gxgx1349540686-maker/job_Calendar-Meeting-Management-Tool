"""Compare the live operations ledger with weekly snapshots."""
import asyncio
import json
import re
from datetime import date, timedelta

DONE = {'是', '已完成', '已闭环', '已完成（负责人反馈）'}


def read(ledger):
    docid = ledger.ensure()['docid']
    result = {}
    for offset in range(0, 10000, 100):
        response = ledger.call(['smartsheet', 'records', 'query', '--docid', docid,
                                '--sql', f'SELECT *, RECORD_ID FROM `事项列表` ORDER BY RECORD_ID LIMIT 100 OFFSET {offset}'])
        value = response['values'][0]
        rows = (json.loads(value) if isinstance(value, str) else value)['rows']
        for row in rows:
            key = row['RECORD_ID']
            if key in result:
                raise ValueError('分页返回了重复记录')
            result[key] = row
        if len(rows) < 100:
            return result
    raise ValueError('台账超过读取上限')


def report(today, rows, baseline):
    groups = {name: [] for name in ('已逾期且进展未更新', '未逾期但本周进展未更新', '本周改为完成', '本周事项有调整')}
    for key, row in rows.items():
        previous = baseline.get(key) if baseline is not None else None
        label = f"{row.get('事项编号','')} {row.get('事项内容','')[:60]}（{row.get('责任人') or '未填责任人'}）"
        done = row.get('状态') in DONE
        deadline = str(row.get('截止日期') or '')
        match = re.fullmatch(r'(\d{4})[-/](\d{1,2})[-/](\d{1,2})(?:（.*）)?', deadline)
        try:
            late = bool(match and date(*map(int, match.groups())) < today)
        except ValueError:
            late = False
        if previous is None:
            if baseline is not None:
                groups['本周事项有调整'].append('新增 ' + label)
            continue
        monday = today - timedelta(days=today.weekday())
        weekly_fields = []
        for field in row:
            match = re.fullmatch(r'(\d{1,2})月(\d{1,2})日.*进展', field)
            if match:
                try:
                    column_day = date(today.year, *map(int, match.groups()))
                except ValueError:
                    continue
                if monday <= column_day <= today:
                    weekly_fields.append(field)
        updated = any(str(row.get(field) or '').strip() for field in weekly_fields)
        if not done and not updated:
            groups['已逾期且进展未更新' if late else '未逾期但本周进展未更新'].append(label)
        if done and previous.get('状态') not in DONE:
            groups['本周改为完成'].append(label)
        changed = [field for field in ('端口','事项类型','事项内容','责任人','截止日期','状态')
                   if (row.get(field) or '') != (previous.get(field) or '')]
        if changed:
            groups['本周事项有调整'].append(label + ' · ' + '、'.join(changed))
    for key in (baseline or {}).keys() - rows.keys():
        old = baseline[key]
        groups['本周事项有调整'].append(f"已移出 {old.get('事项编号','')} {old.get('事项内容','')[:60]}")
    lines = [f'【中台事项跟进｜{today}】共 {len(rows)} 条。']
    if baseline is None:
        lines.append('首次采样，已建立对比基线，无法追溯本周此前的修改。')
    else:
        for title, items in groups.items():
            lines.append(f'**{title}｜{len(items)} 条**')
            lines.extend('- ' + item for item in items[:3])
    lines.append('请中台负责人查看台账并给出指示：催办、增删改事项、调整会议或同步预警。')
    return '\n\n'.join(lines)


def select_baseline(db, monday, day):
    """Prefer the last observation before this week; never use future samples."""
    cutoff = monday.isoformat()
    candidates = list(db.execute(
        'SELECT day, snapshot FROM operations_daily WHERE day<?', (day,)))
    if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='ledger_snapshots'").fetchone():
        candidates.extend(db.execute(
            'SELECT captured_at, snapshot FROM ledger_snapshots WHERE kind=? AND substr(captured_at,1,10)<?',
            ('运营', day)))
    before = [item for item in candidates if item[0][:10] < cutoff]
    if before:
        return (max(before, key=lambda item: item[0])[1],)
    # A first observation within this week cannot establish earlier changes.
    return None


async def dispatch(db, ledger, bot, recipient, current, at):
    if not re.fullmatch(r'(?:[01]\d|2[0-3]):[0-5]\d', at) or current.strftime('%H:%M') < at or current.weekday() != 4:
        return
    day = current.date().isoformat()
    db.execute('CREATE TABLE IF NOT EXISTS operations_daily(day TEXT PRIMARY KEY, snapshot TEXT NOT NULL, delivery TEXT NOT NULL)')
    if db.execute('SELECT 1 FROM operations_daily WHERE day=?', (day,)).fetchone():
        return
    try:
        rows = await asyncio.to_thread(read, ledger)
    except Exception as exc:
        print(f'运营台账核对失败：{exc}', flush=True)
        return
    monday = current.date() - timedelta(days=current.weekday())
    prior = select_baseline(db, monday, day)
    message = report(current.date(), rows, json.loads(prior[0]) if prior else None)
    with db:
        claimed = db.execute('INSERT OR IGNORE INTO operations_daily VALUES (?,?,?)',
                             (day, json.dumps(rows, ensure_ascii=False), '待核验')).rowcount
    if claimed:
        try:
            await bot.send_message(recipient, {'msgtype':'markdown','markdown':{'content':message}})
        except Exception as exc:
            print(f'运营预警发送待核验：{exc}', flush=True)
            return
        with db:
            db.execute("UPDATE operations_daily SET delivery='已发送' WHERE day=?", (day,))
