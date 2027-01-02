-- 20270115_jugemu_mission_lookup.sql を戻す。**続けて migrations/20270107 → 20270108 を当てる**。
-- 20270107 だけの間は試験用の架空の行が返るので、20270108 で実データに戻るまで鍵を休ませる（19ビューの読み取りも同じ間だけ止まる）:
--   1. update jugemu_private.tokens set revoked_at = '2000-01-01T00:00:00Z' where revoked_at is null;
--   2. このファイル → 20270107 → 20270108 を当てる
--   3. update jugemu_private.tokens set revoked_at = null where revoked_at = '2000-01-01T00:00:00Z';
--   4. 照会を1回呼び、data が live と返ることを見る
-- 途中で失敗したら 3 をせず、休ませたまま直す。2000-01-01 は休ませた印で、本当に止めた鍵は戻さない
-- 正本・sync_meta の対応表・鍵・19ビューはそのまま
begin;
drop view if exists jugemu_private.v_decision_state, jugemu_private.v_decision_source, jugemu_private.v_mission_issue, jugemu_private.v_mission, jugemu_private.v_decision_marks;
drop function if exists jugemu_private.from_at(text), jugemu_private.without_known_words(text);
commit;
