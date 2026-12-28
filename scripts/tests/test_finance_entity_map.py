"""finance_entity_map.yaml の口座判定。架空の口座名・金額のみ（通信なし）。"""
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import jarvis_finance_metrics as metrics


def classify(pay='', dep='', method='payment', cat='生活費'):
    row = {'方法': method, 'カテゴリ': cat, '支払元': pay, '入金先': dep, '集計の設定': '常に集計に含める'}
    return metrics.classify_row(row, metrics.load_map())


class CorporateBankRuleTests(unittest.TestCase):
    def test_corporate_bank_account_is_corporate(self):
        self.assertEqual(classify(pay='名古屋銀行(法人,テスト支店)')[0], 'corporate')
        self.assertEqual(classify(dep='名古屋銀行(法人,テスト支店)', method='income')[0], 'corporate')

    def test_star_prefixed_corporate_name_is_still_corporate(self):
        self.assertEqual(classify(pay='★名古屋銀行(法人,テスト支店)')[0], 'corporate')

    def test_personal_life_account_stays_personal(self):
        self.assertEqual(classify(pay='★名古屋銀行(生活子ども)')[0], 'personal')


class PersonalNamedBankRuleTests(unittest.TestCase):
    """アパート経営口座と滋賀銀行は個人名義（2026-12-28）。PayPay銀行は法人のまま。"""

    def test_apartment_and_shiga_accounts_are_personal(self):
        self.assertEqual(classify(pay='★MUFG(アパート経営) テスト支店')[0], 'personal')
        self.assertEqual(classify(dep='★MUFG(アパート経営) テスト支店', method='income')[0], 'personal')
        self.assertEqual(classify(pay='★滋賀銀行 テスト支店')[0], 'personal')

    def test_paypay_bank_stays_corporate(self):
        self.assertEqual(classify(pay='★PayPay銀行 テスト支店')[0], 'corporate')

    def test_category_rule_still_wins_over_account(self):
        # 会社費用は口座が個人名義でも法人のまま
        self.assertEqual(classify(pay='★MUFG(アパート経営) テスト支店', cat='会社費用')[0], 'corporate')
        # 立替の戻りはどの口座に入っても個人
        self.assertEqual(
            classify(dep='★MUFG(アパート経営) テスト支店', method='income', cat='0.4キャッシュバック')[0],
            'personal',
        )


if __name__ == '__main__':
    unittest.main()
