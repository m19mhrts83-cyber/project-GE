-- 20270115_jugemu_mission_lookup.sql を戻す。**続けて migrations/20270107 → 20270108 を当てる**（間は照会がエラーで止まり、中身は出ない）
-- 正本・sync_meta の対応表・鍵・19ビューはそのまま
begin;
drop view if exists jugemu_private.v_decision_state, jugemu_private.v_decision_source, jugemu_private.v_mission_issue, jugemu_private.v_mission;
drop function if exists jugemu_private.from_at(text), jugemu_private.operation_kind(text, text), jugemu_private.looks_private_conclusion(text);
commit;
