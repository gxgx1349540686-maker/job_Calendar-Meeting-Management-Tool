import unittest
from bu_image_layout import normalize


def token(text, x, y):
    return [[[x-5,y-5],[x+5,y-5],[x+5,y+5],[x-5,y+5]],text,.99]


class Layout(unittest.TestCase):
    def fixture(self):
        ocr = [token('周一',100,10),token('周二',200,10),token('周三',300,10),token('周四',400,10),token('周五',500,10),
               token('人事会',400,200),token('9:00',20,50),token('14：00',20,200),token('待定',200,50)]
        parsed = {'周一日期':'2026-11-23','会议':[{'名称':'人事会','日期':'2026-11-27','开始':'13:40','结束':'15:30'}],
                  '待核对':['周二对应待定处无会议名称且无起止时间，无法确定具体会议','人事会地点待确认']}
        return parsed, ocr

    def test_unique_title_column_corrects_model_day_with_evidence(self):
        p,ocr=self.fixture();out=normalize(p,ocr)
        self.assertEqual(out['会议'][0]['日期'],'2026-11-26')
        self.assertEqual(p['会议'][0]['日期'],'2026-11-27')
        self.assertEqual(out['OCR列校验'][0]['模型日期'],'2026-11-27')

    def test_placeholder_is_located_without_inventing_exact_time(self):
        p,ocr=self.fixture();out=normalize(p,ocr)
        self.assertEqual(out['待定占用'],[{'日期':'2026-11-24','名称':'BU待定安排','范围':'上午'}])
        self.assertEqual(out['待核对'],['人事会地点待确认'])

    def test_ambiguous_title_on_multiple_days_is_not_rewritten(self):
        p,ocr=self.fixture();ocr.append(token('人事会',500,200))
        self.assertEqual(normalize(p,ocr)['会议'][0]['日期'],'2026-11-27')

    def test_missing_layout_does_not_guess(self):
        p,ocr=self.fixture();self.assertEqual(normalize(p,[])['会议'],p['会议'])

    def test_optional_null_placeholder_array_is_supported(self):
        p,ocr=self.fixture();p['待定占用']=None
        self.assertEqual(len(normalize(p,ocr)['待定占用']),1)
