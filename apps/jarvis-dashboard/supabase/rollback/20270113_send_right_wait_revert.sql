-- 20270113_send_right_wait.sql を戻す（アイテム835）
-- 1. 20270111_send_rights.sql  2. 20270112_send_right_release.sql を、この順でもう一度流す（関数が前の形に戻る）
-- 3. これを流す（列を外す。先に流すと、列を使う関数が残って止まる）
alter table public.send_rights drop column if exists sender_done;
