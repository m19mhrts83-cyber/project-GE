-- 買付の対象エリアの一覧を確定する（2026-12-11 松野さん回答・アイテム365）
-- 回答: 対象は3県全域（下書きのまま）／海沿い除外は入れない／3県の外（門真・滋賀の一棟AP・静岡の再生AP）は参考のまま。
-- シートの16市・ホークの19市は探す優先の線として残す（この表の対象／参考は変えない。in_planning_sheet と出典もそのまま）。
-- 何度当てても同じ（下書きの行だけ直し、回答の出典は1回だけ足す）。

update public.re_target_areas
set is_draft = false,
    decided_on = date '2026-12-11',
    decided_by = '松野さん（owner）',
    sources = sources || jsonb_build_array(jsonb_build_object(
      'doc', 'アイテム365 松野さん回答（Orca・大佐経由）', 'loc', '決めてほしい所 1〜3 への回答',
      'date', '2026-12-11', 'by', '松野さん（owner）',
      'says', '対象は3県全域／海沿い除外は入れない／3県の外（門真・滋賀の一棟AP・静岡の再生AP）は参考のまま')),
    note = coalesce(note || ' ', '') || 'シートの16市・ホークの19市は探す優先の線として残す（対象／参考とは別）。',
    updated_at = now()
where is_draft
  and scope = 'target'
  and not sources @> '[{"date": "2026-12-11", "by": "松野さん（owner）"}]'::jsonb;
