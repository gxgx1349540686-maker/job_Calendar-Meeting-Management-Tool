import json
import tempfile
import unittest
from unittest.mock import AsyncMock

from workflow import Workflow


class TestWorkflow(unittest.IsolatedAsyncioTestCase):
    async def test_meeting_item_followup(self):
        with tempfile.TemporaryDirectory() as root:
            config = {'model':'test','workflow_roles':{'admin':['统筹人'],'staff':['提报人']}}
            w = Workflow(root,config,None)
            details = {'名称':'项目推进会','部门':'运营','负责人':'甲','召集人':'乙',
                       '必须参会人':['甲'],'时长分钟':30,'周一日期':'2026-11-09'}
            w.extract = AsyncMock(side_effect=[{'名称':'项目推进会'},details,
                {'事项':[{'事项内容':'跟进收缴','建议台账':'运营'}]},details])
            self.assertIn('补充会议',await w.handle('staff','提报会议 项目推进会','1'))
            self.assertIn('没有',await w.handle('admin','确认提报','2'))
            await w.handle('staff','补充会议 周一开','3')
            answer=await w.handle('staff','确认提报','4')
            self.assertEqual(answer,await w.handle('staff','确认提报','4'))
            meeting=w.db.execute('SELECT id FROM meetings').fetchone()[0]
            self.assertIn('跟进收缴',await w.handle('admin',f'登记纪要 {meeting} 讨论后的纪要','5'))
            remote={}
            for kind,ledger in w.ledgers.items():
                remote[kind]=[]
                def call(args,kind=kind,ledger=ledger):
                    payload=json.loads(args[-1]) if '--json' in args else {}
                    if args[0]=='doc': return {'docs':[]}
                    if args[1]=='create': return {'docid':'s3_'+kind}
                    if args[1]=='sheets': return {'sheets':[{'title':'事项列表'}]}
                    if args[1]=='fields': return {'fields':[{'field_title':f,'field_type':'text'} for f in ledger.fields]}
                    if args[2]=='query': return {'values':[json.dumps({'rows':remote[kind]})]}
                    if args[2]=='add':
                        remote[kind].append(dict(payload['records'][0]['values'],RECORD_ID='rec_1'))
                        return {}
                    if args[2]=='update':
                        remote[kind][0].update(payload['records'][0]['values'])
                        return {}
                    raise AssertionError(args)
                ledger.call=call
            fields='端口：运营\n事项类型：跟进\n责任人：甲\n事项内容：跟进收缴\n截止日期：2026-11-13'
            self.assertIn('确认运营登记',await w.handle('admin',f'运营登记\n{fields}\n来源会议编号：{meeting}','6'))
            self.assertIn('已新增一行',await w.handle('admin','确认运营登记','7'))
            self.assertIn('业务决策',await w.handle('admin','业务登记\n'+fields,'8'))
            self.assertIn('已新增一行',await w.handle('admin','确认业务登记','9'))
            self.assertEqual(remote['运营'][0]['来源会议编号'],meeting)
            self.assertEqual(remote['业务'][0]['来源会议编号'],'')
            key=remote['运营'][0]['事项编号']
            self.assertIn('进展已更新',await w.handle('admin',f'反馈事项 运营 {key} 待协调','10'))
            await w.handle('admin',f'从事项提报 运营 {key} 需要协调','11')
            await w.handle('admin','确认提报','12')
            w.db.close()
            for ledger in w.ledgers.values(): ledger.db.close()
            reopened=Workflow(root,config,None)
            self.assertIn(key,await reopened.handle('admin','查询会议 2026-11-09','13'))
            reopened.db.close()
            for ledger in reopened.ledgers.values(): ledger.db.close()
