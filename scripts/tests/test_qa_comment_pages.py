import copy,sys,unittest
from pathlib import Path
sys.path.insert(0,str(Path(__file__).parents[1]))
from jarvis_qa_comment_pages import add_page_route
class CommentPagesTest(unittest.TestCase):
 def test_existing_routes_and_guard_are_unchanged(self):
  source={'api':[{'name':'read','endpoint':'POST /internal/read/comments','steps':[{'check':{'condition':'input.__gateway_secret == fixture'}}],'output':{}}]};before=copy.deepcopy(source)
  result=add_page_route(source);self.assertEqual(source,before);self.assertEqual(result['api'][:-1],source['api']);page=result['api'][-1];self.assertEqual(page['steps'][0],source['api'][0]['steps'][0]);query=page['steps'][-1]['tableFetchMany'];self.assertEqual(query['limit'],500);self.assertEqual(query['orderBy'],'id ASC');self.assertEqual(query['whereRaw']['params'],['input.after_id']);self.assertIn('admin_%',query['whereRaw']['sql'])
 def test_unguarded_or_duplicate_alias_is_rejected(self):
  with self.assertRaises(ValueError):add_page_route({'api':[{'endpoint':'POST /internal/read/comments','steps':[]}]})


def test_release_definition_always_has_comment_pages():
    # 11/21: 公開し直したら /comments-page が消え、参照データが operation_failed になった
    import sys, yaml
    from pathlib import Path
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from jarvis_kamiooya_release_definition import release_definition
    root = Path(__file__).resolve().parents[2]
    src = yaml.safe_load(next(root.glob('215_kamiooya/C1_cursor/*/*/WeStudy_API_secret_admin_upgrade.yaml')).read_text())
    eps = [r['endpoint'] for r in release_definition(src)['api']]
    assert eps.count('POST /internal/read/comments-page') == 1


def test_release_definition_loan_forum_sql_follows_switch():
    # 12/9: 今は運営・松野さんだけ（semantic-search で除く）。Raimo の SQL は APPLY_LOAN_FORUM_SQL=True（全員）の時だけ入る
    # 12/10 A: 入るのは AI 回答の道だけ。検索タブの一覧（listComments・/comments-page）には入れない
    import sys, yaml
    from pathlib import Path
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    import jarvis_kamiooya_release_definition as rd
    root = Path(__file__).resolve().parents[2]
    src = yaml.safe_load(next(root.glob('215_kamiooya/C1_cursor/*/*/WeStudy_API_secret_admin_upgrade.yaml')).read_text())
    names = ('internalReadCommentsPage', 'listComments', 'gatewayRead_listComments', 'sendMessage', 'sendMessageFast')
    def sqls(api):
        return [s['tableFetchMany']['whereRaw']['sql'] for r in api if r['name'] in names for s in r['steps'] if s.get('tableFetchMany', {}).get('table') == 'comments']
    assert rd.APPLY_LOAN_FORUM_SQL is False
    off = sqls(rd.release_definition(yaml.safe_load(yaml.safe_dump(src)))['api'])
    assert off and all(rd.LOAN_FORUM_SQL not in s for s in off)
    rd.APPLY_LOAN_FORUM_SQL = True
    try:
        on = sqls(rd.release_definition(yaml.safe_load(yaml.safe_dump(src)))['api'])
    finally:
        rd.APPLY_LOAN_FORUM_SQL = False
    ai = ('sendMessage', 'sendMessageFast')
    def by_name(api):
        return {r['name']: [s['tableFetchMany']['whereRaw']['sql'] for s in r['steps'] if s.get('tableFetchMany', {}).get('table') == 'comments'] for r in api if r['name'] in names}
    rd.APPLY_LOAN_FORUM_SQL = True
    try:
        named = by_name(rd.release_definition(yaml.safe_load(yaml.safe_dump(src)))['api'])
    finally:
        rd.APPLY_LOAN_FORUM_SQL = False
    assert on and any(rd.LOAN_FORUM_SQL in s for s in on)
    for name, ss in named.items():
        if name in ai:
            assert ss and all(s.count(rd.LOAN_FORUM_SQL) == 1 for s in ss), name
        else:
            assert all(rd.LOAN_FORUM_SQL not in s for s in ss), name
