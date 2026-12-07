"""Standalone create/rename test. Never reads the earlier project's configuration."""
import argparse
import datetime
import json
from pathlib import Path
import re
import shutil
import subprocess


def run_cli(cli, args):
    if Path(cli).suffix.lower() in ('.cmd', '.bat'):
        raise RuntimeError('请通过 --cli 指定官方CLI实际的 wecom-cli.exe，不能指定.cmd/.bat启动器。详见README。')
    proc = subprocess.run([cli, *args], capture_output=True, encoding='utf-8', timeout=60)
    try:
        result = json.loads(proc.stdout)
    except ValueError:
        raise RuntimeError('CLI未返回有效JSON。请检查CLI安装与网络；未自动重试。')
    if proc.returncode or result.get('error') or result.get('errcode', 0):
        raise RuntimeError('企微接口失败；错误码：' + str(result.get('errcode', result.get('error', {}).get('code', 'unknown'))))
    return result


def create_and_rename(call, state_path):
    path = Path(state_path)
    if path.exists():
        state = json.loads(path.read_text(encoding='utf-8'))
    else:
        name = '会议MVP测试-' + datetime.datetime.now().strftime('%Y%m%d-%H%M%S')
        # Intent marker is saved BEFORE creation. A timeout must not cause duplicate creation.
        path.write_text(json.dumps({'stage': 'creation_attempted', 'initial_name': name}, ensure_ascii=False), encoding='utf-8')
        created = call(['smartsheet', 'create', '--json', json.dumps({'name': name}, ensure_ascii=False)])
        docid = created.get('docid')
        if not isinstance(docid, str) or not re.fullmatch(r'[A-Za-z0-9_-]+', docid):
            raise RuntimeError('创建接口没有返回可识别的docid。请按初始名称人工查找，不要直接重复创建。')
        state = {'stage': 'created', 'docid': docid, 'url': created.get('url', ''), 'initial_name': name}
        path.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding='utf-8')
    if not state.get('docid'):
        raise RuntimeError('上次创建结果不确定。请先人工核实该测试文件是否存在；程序不会再次创建。')
    if state['stage'] == 'verified':
        return state
    if state['stage'] == 'created':
        call(['doc', 'names', 'update', '--json', json.dumps({'docid': state['docid'], 'new_name': '新增'}, ensure_ascii=False)])
        state['stage'] = 'renamed'
        path.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding='utf-8')
    found = call(['doc', 'search', '--json', json.dumps({'keywords': ['新增'], 'search_scope': 'title', 'doc_types': ['smartsheet'], 'limit': 100}, ensure_ascii=False)])
    matched = [d for d in found.get('docs', []) if d.get('docid') == state['docid'] and d.get('doc_name') == '新增']
    if not matched:
        raise RuntimeError('改名请求已完成，但搜索尚未验证到同一个docid的名称为“新增”。可能有索引延迟，请稍后重跑；不会重复创建。')
    state['stage'] = 'verified'
    state['final_name'] = '新增'
    path.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding='utf-8')
    return state


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--cli', default=shutil.which('wecom-cli') or '')
    parser.add_argument('--execute', action='store_true', help='实际新建一个智能表格并改名')
    args = parser.parse_args()
    if not args.execute:
        print('预览：新建一个空白企业微信智能表格 → 将文件名称改为“新增” → 按同一docid读回验证。使用 --execute 才会执行。')
    elif not args.cli:
        raise SystemExit('未找到官方 wecom-cli。请先安装并在目标电脑完成官方CLI授权。')
    else:
        try:
            result = create_and_rename(lambda a: run_cli(args.cli, a), Path(__file__).with_name('result.local.json'))
            print(json.dumps(result, ensure_ascii=False, indent=2))
        except (RuntimeError, subprocess.TimeoutExpired) as exc:
            raise SystemExit(str(exc))
