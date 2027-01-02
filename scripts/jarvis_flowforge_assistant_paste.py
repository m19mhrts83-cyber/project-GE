#!/usr/bin/env python3
"""FlowForge の AIアシスタントへ修正文を入力する（試作・2026-11-21）。

AI は呼ばない「プログラム」。本人の Google Chrome で開いている FlowForge のタブに、
AppleScript 経由で JavaScript を実行して入力欄へ文を入れる。

前提:
  - Chrome の「表示 > 開発 / 管理 > Apple Events からの JavaScript を許可」をオン
  - フローの持ち主のブラウザ（最初に保存した Chrome プロフィール）で動かす
  - 既定は入力だけ（送信しない）。--send を付けた時だけ「送信」を押す

安全:
  - 持ち主でないブラウザで /flows/<id> を開くと、空の「新しいフロー」が同じ ID で
    作られてしまう。そのため、先に FlowForge のトップで保存内容を確かめ、
    対象フローが無いブラウザでは編集画面を開かずに止める。
  - 匿名 ID・cookie は読まないし表示しない。

使い方:
  python scripts/jarvis_flowforge_assistant_paste.py --agent 311 --check
  python scripts/jarvis_flowforge_assistant_paste.py --agent 311 --text-file 修正文.txt
  python scripts/jarvis_flowforge_assistant_paste.py --agent 311 --text-file 修正文.txt --send
  python scripts/jarvis_flowforge_assistant_paste.py --agent 311 --undo 1      # 「元に戻す」を1回
  python scripts/jarvis_flowforge_assistant_paste.py --agent 311 --patch-file ops.json --dry-run   # 直接編集の計画だけ
  python scripts/jarvis_flowforge_assistant_paste.py --agent 311 --patch-file ops.json             # 直接編集（AIを通さない）

待ち箱（ChatGPT が MCP の queue_flowforge_edit で置いた、本人了承済みの修正文）:
  python scripts/jarvis_flowforge_assistant_paste.py --queue-list
  python scripts/jarvis_flowforge_assistant_paste.py --queue-once     # 1件拾って送信し、結果を書き戻す
  python scripts/jarvis_flowforge_assistant_paste.py --queue-watch    # 見張り続ける（launchd/install_flowforge_edit_queue_launchd.sh）
  （JARVIS_SUPABASE_URL / JARVIS_SUPABASE_SERVICE_ROLE_KEY は環境変数か .env.jarvis_private。
    .env の場所は JARVIS_ENV_FILE で変えられる。常駐の使い方・設定は launchd/flowforge_edit_queue_runner.sh の先頭）
"""
from __future__ import annotations

import argparse
import fcntl
import json
import os
import subprocess
import sys
import time
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(Path(__file__).resolve().parent))
import jarvis_flowforge_direct_patch as dp  # noqa: E402
BASE = "https://flowforge-259747770348.asia-northeast1.run.app"
TEAM_JSON = REPO / "apps" / "jarvis-dashboard" / "data" / "agentTeam.json"
MAX_CHARS = 2000
QUEUE_TABLE = "flowforge_edit_queue"
REPLY_WAIT_SEC = 120
WATCH_POLL_SEC = 5
QUEUE_EXPIRE_MIN = 60  # 置かれてからこの時間を過ぎた依頼は送らない（了承が古い）
QUEUE_STUCK_MIN = 10
MANUAL_LOCK_WAIT_SEC = 600
# フローの置き場にしている Chrome のプロフィール（既定プロフィール＝Default）
CHROME_PROFILE = os.environ.get("FLOWFORGE_CHROME_PROFILE", "Default")
# 編集の共通ロック（2026-11-22）。待ち箱の常駐・手元の編集・新規作成（jarvis_flowforge_create_flow.py）で共有する。
# worktree が違っても同じ場所を見るよう、~/git-repos 側の .jarvis_state（Git 対象外）に置く
EDIT_LOCK_PATH = Path(
    os.environ.get("FLOWFORGE_EDIT_LOCK")
    or Path.home() / "git-repos" / ".jarvis_state" / "flowforge" / "edit.lock"
)


@contextmanager
def edit_lock(wait_sec: float = 0.0, holder: str = "") -> Iterator[bool]:
    """FlowForge を編集する処理を同時に1つにする（flock。落ちたら OS が外す）。

    取れたら True を渡す。wait_sec 秒待っても取れなければ False（何もしないで戻ること）。
    ファイルには持ち主の pid・用途・時刻だけを書く（秘密は書かない）。
    """
    EDIT_LOCK_PATH.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    fd = os.open(EDIT_LOCK_PATH, os.O_RDWR | os.O_CREAT, 0o600)
    got = False
    try:
        deadline = time.time() + max(0.0, wait_sec)
        while True:
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                got = True
                break
            except BlockingIOError:
                if time.time() >= deadline:
                    break
                time.sleep(2)
        if got:
            os.ftruncate(fd, 0)
            os.write(fd, json.dumps({"pid": os.getpid(), "holder": holder,
                                     "at": datetime.now(timezone.utc).isoformat(timespec="seconds")}).encode())
        yield got
    finally:
        if got:
            fcntl.flock(fd, fcntl.LOCK_UN)
        os.close(fd)


def edit_lock_holder() -> dict[str, Any]:
    """いまロックを持っている処理（表示用。読めなければ空）。"""
    try:
        return json.loads(EDIT_LOCK_PATH.read_text() or "{}")
    except Exception:
        return {}


def flow_id_for_agent(agent_id: str) -> str:
    data = json.loads(TEAM_JSON.read_text(encoding="utf-8"))
    for a in data.get("agents", []):
        if a.get("id") == agent_id and a.get("flowforge_id"):
            return str(a["flowforge_id"])
        # 1社員に複数フローがある時の枝（例: 315-B）。315 は本体（315-A）のまま
        for x in a.get("extra_flows") or []:
            if x.get("id") == agent_id and x.get("flowforge_id"):
                return str(x["flowforge_id"])
    raise SystemExit(f"flowforge_id が見つかりません: agent {agent_id}")


def osa(script: str) -> str:
    r = subprocess.run(["osascript", "-e", script], capture_output=True, text=True)
    if r.returncode != 0:
        raise RuntimeError(r.stderr.strip() or "osascript failed")
    return r.stdout.strip()


def as_str(s: str) -> str:
    """AppleScript の文字列リテラルへ。"""
    return '"' + s.replace("\\", "\\\\").replace('"', '\\"') + '"'


def find_tabs(url_part: str) -> list[tuple[int, int]]:
    """URL に url_part を含むタブをすべて返す（Chrome の全ウィンドウ・全プロフィール）。"""
    out = osa(
        'tell application "Google Chrome"\n'
        '  set hits to ""\n'
        "  repeat with wi from 1 to (count of windows)\n"
        "    repeat with ti from 1 to (count of tabs of window wi)\n"
        f"      if (URL of tab ti of window wi) contains {as_str(url_part)} then\n"
        '        set hits to hits & (id of window wi as text) & "," & (id of tab ti of window wi as text) & ";"\n'
        "      end if\n"
        "    end repeat\n"
        "  end repeat\n"
        "  return hits\n"
        "end tell"
    )
    tabs = []
    for part in out.split(";"):
        if part.strip():
            w, t = part.split(",")
            tabs.append((int(w), int(t)))
    return tabs


def find_tab(url_part: str) -> tuple[int, int] | None:
    tabs = find_tabs(url_part)
    return tabs[0] if tabs else None


def run_js(win: int, tab: int, js: str) -> str:
    return osa(
        'tell application "Google Chrome" to execute '
        f"tab id {tab} of window id {win} javascript {as_str(js)}"
    )


def run_main(win: int, tab: int, expr: str) -> str:
    """ページ本体の世界（main world）で JS の式を実行し、文字列の結果を受け取る。

    AppleScript の execute javascript は隔離された世界で動き、画面の内部（React）に届かない。
    FlowForge は inline script を許している（eval は不可）ので、script 要素で式を入れ、結果を属性で受け取る。
    """
    inner = (
        "try{document.documentElement.setAttribute('data-ffmw',String(" + expr.strip() + "))}"
        "catch(e){document.documentElement.setAttribute('data-ffmw','ERR:'+e)}"
    )
    outer = (
        "(function(){document.documentElement.removeAttribute('data-ffmw');"
        "var s=document.createElement('script');s.textContent=" + json.dumps(inner, ensure_ascii=False) + ";"
        "document.documentElement.appendChild(s);s.remove();"
        "var r=document.documentElement.getAttribute('data-ffmw');"
        "document.documentElement.removeAttribute('data-ffmw');return r||'NO_RESULT';})()"
    )
    return run_js(win, tab, outer)


def open_tab(url: str) -> None:
    osa(
        'tell application "Google Chrome"\n'
        "  tell front window to make new tab with properties "
        f"{{URL:{as_str(url)}}}\n"
        "end tell"
    )


def open_in_home_profile(url: str) -> None:
    """置き場の Chrome プロフィールで URL を開く（Chrome が閉じていても、そのプロフィールで開く）。"""
    subprocess.run(
        ["open", "-na", "Google Chrome", "--args", f"--profile-directory={CHROME_PROFILE}", url],
        check=False,
    )


JS_OWNS = """
(function(){try{
  var raw=JSON.parse(localStorage.getItem('flowforge:flows')||'null');
  var fl=raw&&raw.state&&raw.state.flows||{};
  var f=fl[%(fid)s];
  var t={}; if(f){(f.nodes||[]).forEach(function(n){t[n.id]=(n.data||{}).title||n.id;});}
  return JSON.stringify({ok:true,count:Object.keys(fl).length,has:!!f,
    nodes:f?(f.nodes||[]).length:0,name:f?f.name:null,updatedAt:f?f.updatedAt:null,
    edges:f?(f.edges||[]).map(function(e){return t[e.source]+' → '+t[e.target];}):[],
    titles:f?(f.nodes||[]).map(function(n){return t[n.id];}):[]});
}catch(e){return JSON.stringify({ok:false,error:String(e)});}})()
"""

JS_STATE = """
(function(){
  var ta=document.querySelector('textarea[placeholder*="AI Assistant"]');
  var btn=[].slice.call(document.querySelectorAll('button')).filter(function(b){
    return (b.innerText||'').replace(/\\s/g,'').indexOf('送信')===0;})[0];
  var txt=document.body.innerText||'';
  return JSON.stringify({textarea:!!ta,send:!!btn,sendDisabled:btn?btn.disabled:null,
    syncFailed:txt.indexOf('同期失敗')>=0,
    turnLimit:txt.indexOf('ターンに達しました')>=0});
})()
"""

# AIアシスタントの会話は 10 ターンで打ち切られる。「新しい会話」を押すと続けられる（フローはそのまま）
JS_NEW_CHAT = """
(function(){
  var b=[].slice.call(document.querySelectorAll('button')).filter(function(b){
    return (b.innerText||'').replace(/\\s/g,'').indexOf('新しい会話')>=0;})[0];
  if(!b) return 'no_button';
  if(b.disabled) return 'disabled';
  b.click();
  return 'clicked';
})()
"""

JS_FILL = """
(function(){
  var ta=document.querySelector('textarea[placeholder*="AI Assistant"]');
  if(!ta) return 'no_textarea';
  var set=Object.getOwnPropertyDescriptor(HTMLTextAreaElement.prototype,'value').set;
  set.call(ta,%(text)s);
  ta.dispatchEvent(new Event('input',{bubbles:true}));
  ta.focus();
  return 'filled:'+ta.value.length;
})()
"""

JS_SEND = """
(function(){
  var btn=[].slice.call(document.querySelectorAll('button')).filter(function(b){
    return (b.innerText||'').replace(/\\s/g,'').indexOf('送信')===0;})[0];
  if(!btn) return 'no_button';
  if(btn.disabled) return 'disabled';
  btn.click();
  return 'sent';
})()
"""


JS_UNDO = """
(function(){
  var b=[].slice.call(document.querySelectorAll('button')).filter(function(b){
    return ((b.innerText||'')+(b.getAttribute('aria-label')||'')).indexOf('元に戻す')>=0;})[0];
  if(!b) return 'no_button';
  if(b.disabled) return 'disabled';
  b.click();
  return 'clicked';
})()
"""

UNDO_MAX_PRESSES = 6

JS_SNAPSHOT = """
(function(){
  var txt=document.body.innerText||'';
  var a=txt.lastIndexOf('AI Assistant\\n');
  var b=txt.indexOf('\\n送信',a);
  var ta=document.querySelector('textarea[placeholder*="AI Assistant"]');
  return JSON.stringify({len:txt.length,
    reply:(a>=0&&b>a)?txt.slice(a+13,b).trim().slice(0,1500):'',
    inputEmpty:ta?ta.value==='':null,
    syncFailed:txt.indexOf('同期失敗')>=0});
})()
"""


class PasteStop(Exception):
    """安全のために止めた（code は終了コード）。"""

    def __init__(self, code: int, message: str):
        super().__init__(message)
        self.code = code


def tab_freshness(tab: tuple[int, int]) -> list[str]:
    """このタブのメモリが、ブラウザの保存内容より古くないか。食い違いの一覧（空なら最新）。"""
    raw = run_main(*tab, dp.js_freshness())
    try:
        got = json.loads(raw)
    except Exception:
        raise PasteStop(10, f"画面の保存部品を読めませんでした（{raw[:120]}）")
    if not got.get("ok"):
        raise PasteStop(10, f"画面の保存部品を読めませんでした（{got.get('error')}）")
    return dp.stale_reasons(got["memory"], got["stored"])


def ensure_fresh_tab(tab: tuple[int, int], fid: str) -> tuple[int, int]:
    """古いタブなら読み込み直す。直らなければ止める（古い内容で他のフローを上書きしないため）。"""
    reasons = tab_freshness(tab)
    if not reasons:
        return tab
    print("このタブは古い内容を持っています。読み込み直します:", reasons[:3], flush=True)
    osa(f'tell application "Google Chrome" to reload tab id {tab[1]} of window id {tab[0]}')
    time.sleep(6)
    again = next((t for t in find_tabs(f"/flows/{fid}") if t[0] == tab[0]), None)
    if again is None:
        raise PasteStop(6, "読み込み直した後、編集画面のタブが見つかりません")
    reasons = tab_freshness(again)
    if reasons:
        raise PasteStop(14, "タブを読み込み直しても、保存内容と食い違っています。別のタブが同時に書いている可能性があります: " + " / ".join(reasons[:3]))
    return again


def reload_other_editor_tabs(tab: tuple[int, int], fid: str) -> int:
    """編集の後、同じブラウザの他の FlowForge 編集タブを読み込み直す。

    他のタブは編集前の内容をメモリに持ったままなので、そのまま編集されると今回の変更が上書きで消える。
    同じ保存内容を持つタブ（＝同じプロフィール）だけを対象にする。
    """
    n = 0
    for other in find_tabs(BASE + "/flows/"):
        if other == tab:
            continue
        try:
            owns = json.loads(run_js(*other, JS_OWNS % {"fid": json.dumps(fid)}))
        except Exception:
            continue  # 別プロフィール（読めない）
        if not owns.get("has"):
            continue
        try:
            osa(f'tell application "Google Chrome" to reload tab id {other[1]} of window id {other[0]}')
            n += 1
        except Exception:
            pass
    if n:
        print(f"他の FlowForge 編集タブを {n} 個読み込み直しました", flush=True)
    return n


def flow_counts(tab: tuple[int, int], fid: str) -> dict[str, Any]:
    return json.loads(run_js(*tab, JS_OWNS % {"fid": json.dumps(fid)}))


def prepare(fid: str, need_assistant: bool = True) -> tuple[tuple[int, int], dict[str, Any]]:
    """持ち主の確認 → 編集画面のタブを返す。持ち主でなければ編集画面を開かない。"""
    edit_part = f"/flows/{fid}"
    # FlowForge のタブは複数のプロフィールにありうる。対象フローを持つタブ（＝持ち主）を探す。
    # 許可設定がオフのプロフィールのタブは読めないので飛ばす。
    def look() -> tuple[list[tuple[int, int]], tuple[int, int] | None, dict[str, Any], int]:
        try:
            cands = find_tabs(BASE)
        except Exception:
            cands = []  # Chrome が起動していない等
        hit, info, bad = None, {}, 0
        for cand in cands:
            try:
                got = json.loads(run_js(*cand, JS_OWNS % {"fid": json.dumps(fid)}))
            except Exception:
                bad += 1
                continue
            if got.get("ok") and got.get("has") and got.get("nodes", 0) > 2:
                return cands, cand, got, bad
            info = info or got
        return cands, hit, info, bad

    candidates, owner_tab, owns, unreadable = look()
    if owner_tab is None:
        # トップページは開いても空のフローを作らない。置き場のプロフィールで開いて探し直す
        open_in_home_profile(BASE + "/")
        time.sleep(6)
        candidates, owner_tab, owns, unreadable = look()
    if not candidates:
        raise PasteStop(6, "FlowForge のタブを開けませんでした")
    print("持ち主確認:", {k: owns.get(k) for k in ("ok", "count", "has", "nodes", "updatedAt")},
          f"（見たタブ {len(candidates)}・読めないタブ {unreadable}）")
    if owner_tab is None:
        if unreadable == len(candidates):
            raise PasteStop(8, "FlowForge のタブを読めません。置き場の Chrome で「Apple Events からの JavaScript を許可」がオンか確かめてください。")
        raise PasteStop(2, "対象フローの持ち主のタブが見つかりません。編集画面は開かずに止めます。")
    tab = next((t for t in find_tabs(edit_part) if t[0] == owner_tab[0]), None)
    if tab is None and edit_part in osa(
        f'tell application "Google Chrome" to return URL of tab id {owner_tab[1]} of window id {owner_tab[0]}'
    ):
        tab = owner_tab
    if tab is None:
        # 持ち主のウィンドウの中で開く（別プロフィールで開くと空のフローができる）
        new_id = osa(
            'tell application "Google Chrome" to tell window id '
            f"{owner_tab[0]}\n"
            "set previousActive to active tab index\n"
            f"set fresh to make new tab with properties {{URL:{as_str(BASE + edit_part)}}}\n"
            "set freshId to id of fresh\n"
            "set active tab index to previousActive\n"
            "return freshId\nend tell"
        )
        tab = (owner_tab[0],int(new_id))
        time.sleep(5)
        url = osa(f'tell application "Google Chrome" to return URL of tab id {tab[1]} of window id {tab[0]}')
        if edit_part not in url:
            raise PasteStop(6,"new background tab did not retain the owned flow URL")
    if tab is None:
        raise PasteStop(6, "編集画面のタブが見つかりません")
    tab = ensure_fresh_tab(tab, fid)
    owns = flow_counts(tab, fid)  # 読み込み直した場合に備えて取り直す
    state = json.loads(run_js(*tab, JS_STATE))
    print("画面の状態:", state)
    if state.get("syncFailed"):
        raise PasteStop(3, "画面に「同期失敗」が出ています。止めます。")
    if not need_assistant:
        return tab, owns  # 取り消しは AIアシスタントの入力欄を使わない
    if state.get("turnLimit"):
        res = run_js(*tab, JS_NEW_CHAT)
        print("会話が上限に達していたので、新しい会話を始めます:", res)
        time.sleep(2)
        state = json.loads(run_js(*tab, JS_STATE))
        print("画面の状態:", state)
        if state.get("turnLimit") or not state.get("textarea"):
            raise PasteStop(9, "AIアシスタントの会話が上限に達していて、新しい会話を始められませんでした。")
    if not state.get("textarea") or not state.get("send"):
        raise PasteStop(4, "AIアシスタントの入力欄か送信ボタンが見つかりません。画面の作りが変わった可能性があります。")
    return tab, owns


def fill(tab: tuple[int, int], text: str) -> None:
    res = run_js(*tab, JS_FILL % {"text": json.dumps(text)})
    print("入力:", res)
    if not res.startswith("filled:"):
        raise PasteStop(4, f"入力できませんでした（{res}）")


def send_and_wait(tab: tuple[int, int], fid: str, before: dict[str, Any]) -> dict[str, Any]:
    """送信し、AIアシスタントの返事が落ち着くまで待つ。前後のノード数などを返す。"""
    time.sleep(0.5)
    res = run_js(*tab, JS_SEND)
    print("送信:", res)
    if res != "sent":
        raise PasteStop(5, f"送信できませんでした（{res}）")
    last_len, stable, snap = -1, 0, {}
    deadline = time.time() + REPLY_WAIT_SEC
    while time.time() < deadline:
        time.sleep(4)
        snap = json.loads(run_js(*tab, JS_SNAPSHOT))
        if snap.get("reply") and snap.get("len") == last_len:
            stable += 1
            if stable >= 2:
                break
        else:
            stable = 0
        last_len = snap.get("len", -1)
    after = flow_counts(tab, fid)
    return {
        "reply": snap.get("reply", ""),
        "reply_settled": stable >= 2,
        "sync_failed": bool(snap.get("syncFailed")),
        **diff_states(before, after),
    }


def list_diff(before: list[str], after: list[str]) -> tuple[list[str], list[str]]:
    """（増えたもの, 消えたもの）。同じ名前が複数あっても数で比べる。"""
    b, a = list(before), list(after)
    for x in list(a):
        if x in b:
            b.remove(x)
            a.remove(x)
    return a, b


def diff_states(before: dict[str, Any], after: dict[str, Any]) -> dict[str, Any]:
    """送信の前後で、増えた／消えた矢印とノードを出す（頼んでいない変更に気づくため）。"""
    e_add, e_del = list_diff(before.get("edges") or [], after.get("edges") or [])
    n_add, n_del = list_diff(before.get("titles") or [], after.get("titles") or [])
    return {
        "nodes_before": before.get("nodes"),
        "nodes_after": after.get("nodes"),
        "updatedAt_before": before.get("updatedAt"),
        "updatedAt_after": after.get("updatedAt"),
        "changed": before.get("updatedAt") != after.get("updatedAt"),
        "edges_added": e_add,
        "edges_removed": e_del,
        "nodes_added": n_add,
        "nodes_removed": n_del,
    }


def undo_to(tab: tuple[int, int], fid: str, target_updated_at: str | None, presses: int | None) -> dict[str, Any]:
    """「元に戻す」を押す。target_updated_at があれば、その更新日時に戻るまで（最大 UNDO_MAX_PRESSES 回）。"""
    before = flow_counts(tab, fid)
    cur, pressed, stopped = before, 0, ""
    limit = presses if presses else UNDO_MAX_PRESSES
    while pressed < limit:
        if target_updated_at and cur.get("updatedAt") == target_updated_at:
            break
        res = run_js(*tab, JS_UNDO)
        if res != "clicked":
            stopped = res
            break
        pressed += 1
        time.sleep(1.5)
        cur = flow_counts(tab, fid)
    out = diff_states(before, cur)
    if pressed:
        out["other_tabs_reloaded"] = reload_other_editor_tabs(tab, fid)
    out["undo_presses"] = pressed
    out["reached_target"] = (cur.get("updatedAt") == target_updated_at) if target_updated_at else None
    if stopped:
        out["undo_stopped"] = stopped
    return out


def assistant_edit(fid: str, text: str, lock_structure: bool = False) -> dict[str, Any]:
    """AIアシスタントへ修正文を送る。lock_structure なら、ノードか矢印が増減した時に送信前まで戻す。

    戻したかどうかは結果の rolled_back に入る（キーが無ければ、戻す必要が無かった）。
    """
    tab, owns = prepare(fid)
    fill(tab, text)
    result = send_and_wait(tab, fid, owns)
    structure_changed = any(result.get(k) for k in ("edges_added", "edges_removed", "nodes_added", "nodes_removed"))
    if lock_structure and structure_changed:
        back = undo_to(tab, fid, owns.get("updatedAt"), None)
        result["rolled_back"] = bool(back.get("reached_target"))
        result["rollback"] = {k: back.get(k) for k in ("undo_presses", "reached_target", "undo_stopped")}
    result["other_tabs_reloaded"] = reload_other_editor_tabs(tab, fid)
    return result


# ---------- 直接編集（AIアシスタントを通さない） ----------

JS_SYNC_TEXT = """
(function(){var m=(document.body.innerText||'').match(/クラウド同期済|クラウド同期中[^\\n]*|ローカル保存済|同期失敗[^\\n]*/);return m?m[0]:'';})()
"""


def read_store(tab: tuple[int, int], fid: str) -> dict[str, Any]:
    raw = run_main(*tab, dp.js_snapshot(fid))
    try:
        got = json.loads(raw)
    except Exception:
        raise PasteStop(10, f"画面の保存部品を読めませんでした（{raw[:120]}）")
    if not got.get("ok"):
        raise PasteStop(10, f"画面の保存部品を読めませんでした（{got.get('error')}）。FlowForge の画面の作りが変わった可能性があります。")
    return got["snap"]


def wait_sync(tab: tuple[int, int], timeout: float = 20.0) -> str:
    text, deadline = "", time.time() + timeout
    while time.time() < deadline:
        time.sleep(1.5)
        text = run_js(*tab, JS_SYNC_TEXT)
        if "同期済" in text or "同期失敗" in text:
            break
    return text


def read_all_flows(tab: tuple[int,int]) -> dict[str, Any]:
    return json.loads(run_main(*tab,"(function(){"+dp.JS_FIND_API+
        "var a=__ffApi();if(!a)throw new Error('store_not_found');return JSON.stringify(a.getState().flows);})()"))


def other_flow_diffs(backup: Path, tab: tuple[int,int], fid: str) -> list[str]:
    before=json.loads(backup.read_text())["flows"]
    after=read_all_flows(tab)
    return ["other flow changed: "+key for key in before.keys() | after.keys()
            if key != fid and before.get(key) != after.get(key)]


def backup_store(tab: tuple[int, int], label: str) -> Path:
    """Owner-store snapshot outside Git, before any mutation."""
    from datetime import datetime, timezone
    import uuid
    raw = run_main(*tab, "(function(){" + dp.JS_FIND_API +
        "var a=__ffApi();if(!a)throw new Error('store_not_found');return JSON.stringify(a.getState().flows);})()")
    flows = json.loads(raw)
    folder = REPO / ".jarvis_state" / "flowforge_backups"
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / (datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S") + "_" + uuid.uuid4().hex + ".json")
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w") as stream:
        json.dump({"label": label, "flows": flows}, stream, ensure_ascii=False)
    return path


def sync_owned(tab: tuple[int,int], fid: str) -> dict[str, Any]:
    """Same session + sync endpoints as the UI; no AI and no credentials returned."""
    owns = json.loads(run_js(*tab, JS_OWNS % {"fid": json.dumps(fid)}))
    if not owns.get("has") or tab_freshness(tab):
        raise dp.PatchError("owner/freshness check failed before sync")
    key = "data-jarvis-sync"
    js = ("(function(){document.documentElement.removeAttribute('"+key+"');"
          "var raw=JSON.parse(localStorage.getItem('flowforge:flows')||'null');"
          "var f=raw&&raw.state&&raw.state.flows["+json.dumps(fid)+"];"
          "var anon=localStorage.getItem('flowforge:anon-id');"
          "if(!f||!anon)return 'missing_owner';"
          "(async function(){try{var session=await fetch('/api/session',{method:'POST',credentials:'same-origin',cache:'no-store'});"
          "if(!session.ok)throw new Error('session_'+session.status);"
          "var r=await fetch('/api/flows/sync',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({anonId:anon,flow:f})});"
          "var b=await r.json().catch(function(){return {};});"
          "document.documentElement.setAttribute('"+key+"',JSON.stringify({ok:r.ok,status:r.status,detail:b.detail||b.error||null}));"
          "}catch(e){document.documentElement.setAttribute('"+key+"',JSON.stringify({ok:false,detail:String(e)}));}})();return 'started';})()")
    if run_js(*tab,js) != "started": return {"ok":False,"detail":"missing_owner"}
    for _ in range(25):
        time.sleep(0.5)
        raw=run_js(*tab,"document.documentElement.getAttribute('"+key+"')||''")
        if raw: return json.loads(raw)
    return {"ok":False,"detail":"sync_timeout"}


def direct_create(flow: dict[str, Any], dry_run: bool = False) -> dict[str, Any]:
    """Create only an absent ID on the home profile; never open an unknown edit URL."""
    from datetime import datetime, timezone
    import jarvis_flowforge_migrate_to_home as mg
    planned = dp.validate_flow(flow)
    tab = mg.home_tab()  # only the safe index page if no owner tab exists
    if any(f["id"] == planned["id"] for f in mg.list_flows(tab)):
        raise dp.PatchError("flow id already exists; creation refused")
    reasons = tab_freshness(tab)
    if reasons:
        raise dp.PatchError("stale tab: " + "; ".join(reasons))
    if dry_run:
        return {"dry_run": True, "flow_id": planned["id"], "nodes": len(planned["nodes"])}
    backup = backup_store(tab, "before create " + planned["id"])
    native = dp.native_flow(planned)
    native["createdAt"] = native["updatedAt"] = datetime.now(timezone.utc).isoformat()
    js = ("(function(){" + dp.JS_FIND_API + "var api=__ffApi();if(!api)return JSON.stringify({ok:false,error:'store_not_found'});"
          + "var f=" + json.dumps(native, ensure_ascii=False) + ";"
          + "if(api.getState().flows[f.id])return JSON.stringify({ok:false,error:'flow_exists'});"
          + "api.getState().loadFlow(f);return JSON.stringify({ok:true,snap:__ffSnap(api,f.id)});})()")
    res = json.loads(run_main(*tab, js))
    actual = res.get("snap") or {}
    diffs = dp.compare_to_expected(planned, actual)
    diffs.extend(other_flow_diffs(backup,tab,planned["id"]))
    ok = (res.get("ok") and not diffs and actual.get("name") == planned["name"]
          and actual.get("description") == planned["description"])
    rolled = False
    if not ok and actual.get("updatedAt"):
        # Compensate this creation only; never restore unrelated flows over user edits.
        js = ("(function(){" + dp.JS_FIND_API + "var a=__ffApi(),s=a.getState(),id=" + json.dumps(planned["id"]) + ";"
              + "if(s.flows[id]&&s.flows[id].updatedAt===" + json.dumps(actual["updatedAt"]) + "){s.deleteFlow(id);return !a.getState().flows[id];}return false;})()")
        rolled = run_main(*tab, js) == "true"
    sync = sync_owned(tab,planned["id"]) if ok else {"ok":False}
    return {"verified": bool(ok and sync.get("ok")), "local_verified":bool(ok),
            "sync":sync,"flow_id": planned["id"], "backup_path": str(backup),
            "unexpected": diffs, "rolled_back": rolled}


def direct_patch(fid: str, ops: list[dict[str, Any]], dry_run: bool = False,
                 tab: tuple[int, int] | None = None) -> dict[str, Any]:
    """ノード ID・矢印 ID を指定した直接編集。計画 → 実行 → 検証 → 違えば1手戻す。

    戻り値の verified が True なら、計画どおりの変更だけが入っている。
    計画の段階で問題があれば dp.PatchError（何も適用していない）。
    tab: 呼び出し側がすでに持ち主の編集タブ（window id, tab id）を持っている時に渡す
    （新規作成の CLI。別のタブを開かず、そのタブの鮮度だけ確かめ直す）。
    """
    if tab is None:
        tab, _ = prepare(fid, need_assistant=False)
    else:
        tab = ensure_fresh_tab(tab, fid)
        if json.loads(run_js(*tab, JS_STATE)).get("syncFailed"):
            raise PasteStop(3, "画面に「同期失敗」が出ています。止めます。")
    before = read_store(tab, fid)
    plan = dp.plan_patch(before, ops)  # ここで PatchError なら何も変えていない
    out: dict[str, Any] = {
        "mode": "direct_patch",
        "steps": len(plan["steps"]),
        "notes": plan["notes"],
        "updatedAt_before": before.get("updatedAt"),
        "planned": dp.summarize_change(before, plan["expected"]),
    }
    if dry_run:
        out["dry_run"] = True
        return out

    out["backup_path"] = str(backup_store(tab, "before patch " + fid))
    raw = run_main(*tab, dp.js_apply(fid, plan["steps"], dp.HISTORY_LABEL))
    try:
        res = json.loads(raw)
    except Exception:
        res = {"ok": False, "error": raw[:200], "snap": None}
    after = res.get("snap") or read_store(tab, fid)
    diffs = dp.compare_to_expected(plan["expected"], after)
    diffs.extend(other_flow_diffs(Path(out["backup_path"]),tab,fid))
    if res.get("ok") and not diffs:
        cloud = sync_owned(tab,fid)
        out["cloud_sync"] = cloud
        if not cloud.get("ok"):
            diffs.append("cloud_sync_failed")
    if res.get("ok") and not diffs:
        out.update(dp.summarize_change(before, after))
        out["verified"] = True
        out["updatedAt_after"] = after.get("updatedAt")
        out["changed"] = before.get("updatedAt") != after.get("updatedAt")
        out["sync"] = wait_sync(tab)
        out["sync_failed"] = "同期失敗" in out["sync"]
        out["other_tabs_reloaded"] = reload_other_editor_tabs(tab, fid)
        return out

    # 計画と違う。直接編集は履歴1件なので、1手戻せば実行前になる。
    # いちばん上の履歴が自分の入れたものである時だけ戻し、戻せたかも確かめる
    # （履歴は件数に上限があるので、件数ではなく名前で確かめる）
    out["verified"] = False
    out["apply_error"] = res.get("error")
    out["unexpected"] = diffs[:20]
    rolled = False
    if after.get("historyTop") == dp.HISTORY_LABEL:
        back = json.loads(run_main(*tab, dp.js_undo_once(fid)))
        rolled = bool(back.get("snap")) and dp.same_state(
            {k: before[k] for k in ("nodes", "edges")}, {k: back["snap"][k] for k in ("nodes", "edges")}
        )
    out["rolled_back"] = rolled
    out["sync"] = wait_sync(tab)
    out["other_tabs_reloaded"] = reload_other_editor_tabs(tab, fid)
    if not rolled:
        out["needs_attention"] = "自動では元に戻せませんでした。FlowForge の画面で状態を確かめてください"
    return out


# ---------- 待ち箱 ----------

SECRET_ENV = ("JARVIS_SUPABASE_URL", "JARVIS_SUPABASE_SERVICE_ROLE_KEY")


def env_file_candidates() -> list[Path]:
    """秘密の .env の候補。JARVIS_ENV_FILE（無ければ JARVIS_PRIVATE_ENV_FILE）を指定した時はそれだけ。

    省略時は従来どおり <リポ>/.env.jarvis_private → ~/git-repos/.env.jarvis_private（最初にある1つを読む）。
    """
    explicit = os.environ.get("JARVIS_ENV_FILE") or os.environ.get("JARVIS_PRIVATE_ENV_FILE")
    if explicit:
        return [Path(explicit).expanduser()]
    return [REPO / ".env.jarvis_private", Path.home() / "git-repos" / ".env.jarvis_private"]


def redact(text: str) -> str:
    """ログへ出す文から鍵の値を伏せる（Supabase のエラー文などに混ざった時の備え）。"""
    key = (os.environ.get("JARVIS_SUPABASE_SERVICE_ROLE_KEY") or "").strip()
    return text.replace(key, "***") if len(key) >= 8 else text


def load_env() -> None:
    """.env.jarvis_private から Supabase の2項目だけ読む（値は表示しない）。"""
    need = SECRET_ENV
    if all(os.environ.get(k) for k in need):
        return
    for env in env_file_candidates():
        if not env.exists():
            continue
        for line in env.read_text(encoding="utf-8", errors="ignore").splitlines():
            line = line.strip()
            if line.startswith("export "):
                line = line[7:]
            k, sep, v = line.partition("=")
            if sep and k.strip() in need and not os.environ.get(k.strip()):
                os.environ[k.strip()] = v.strip().strip('"').strip("'")
        return


def queue_client() -> Any:
    load_env()
    url = (os.environ.get("JARVIS_SUPABASE_URL") or "").strip()
    key = (os.environ.get("JARVIS_SUPABASE_SERVICE_ROLE_KEY") or "").strip()
    if not url or not key:
        raise SystemExit("JARVIS_SUPABASE_* 未設定")
    from supabase import create_client

    return create_client(url, key)


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def queue_list() -> int:
    sb = queue_client()
    rows = (
        sb.table(QUEUE_TABLE)
        .select("id, agent_id, status, created_at, finished_at")
        .order("created_at", desc=True)
        .limit(10)
        .execute()
        .data
        or []
    )
    for r in rows:
        print(r["created_at"][:19], r["agent_id"], r["status"], r["id"])
    if not rows:
        print("待ち箱は空です")
    return 0


def queue_housekeeping(sb: Any) -> None:
    """古い依頼は送らない。止まったままの running は error にする。"""
    from datetime import timedelta

    now = datetime.now(timezone.utc)
    old = (now - timedelta(minutes=QUEUE_EXPIRE_MIN)).isoformat()
    sb.table(QUEUE_TABLE).update(
        {"status": "cancelled", "finished_at": now_iso(), "error": f"置かれてから{QUEUE_EXPIRE_MIN}分を過ぎたため送りませんでした"}
    ).eq("status", "queued").lt("created_at", old).execute()
    stuck = (now - timedelta(minutes=QUEUE_STUCK_MIN)).isoformat()
    sb.table(QUEUE_TABLE).update(
        {"status": "error", "finished_at": now_iso(), "error": "処理の途中で止まりました。フローの状態を確かめてください"}
    ).eq("status", "running").lt("started_at", stuck).execute()


def queue_watch() -> int:
    """待ち箱を見張り続ける（launchd 常駐用）。1件ずつ処理し、失敗しても止まらない。"""
    print(f"待ち箱の見張りを始めます（{WATCH_POLL_SEC}秒ごと・置き場 {CHROME_PROFILE}）", flush=True)
    sb = None
    fails = 0
    while True:
        try:
            if sb is None:
                sb = queue_client()
            queue_housekeeping(sb)
            queue_once(sb, quiet_when_empty=True)
            fails = 0
        except Exception as e:
            fails += 1
            sb = None
            print("見張りの失敗:", redact(str(e))[:200], flush=True)
        time.sleep(WATCH_POLL_SEC if fails == 0 else min(300, 10 * fails))


def queue_once(sb: Any = None, quiet_when_empty: bool = False) -> int:
    """1件拾って処理する。編集の共通ロックが他の処理（新規作成など）に取られていれば、拾わずに戻る。"""
    with edit_lock(0, "queue") as got:
        if not got:
            if not quiet_when_empty:
                print("他の FlowForge 編集が処理中なので、今回は拾いません:", edit_lock_holder().get("holder"))
            return 0
        return _queue_once_locked(sb, quiet_when_empty)


def _queue_once_locked(sb: Any = None, quiet_when_empty: bool = False) -> int:
    sb = sb or queue_client()
    queue_housekeeping(sb)
    rows = (
        sb.table(QUEUE_TABLE).select("*").eq("status", "queued").order("created_at").limit(1).execute().data
        or []
    )
    if not rows:
        if not quiet_when_empty:
            print("待ち箱は空です")
        return 0
    row = rows[0]
    got = (
        sb.table(QUEUE_TABLE)
        .update({"status": "running", "started_at": now_iso()})
        .eq("id", row["id"])
        .eq("status", "queued")
        .execute()
        .data
    )
    if not got:
        print("他の実行が先に拾いました")
        return 0
    print(f"拾いました: {row['id']} agent={row['agent_id']} kind={row.get('kind') or 'edit'}", flush=True)

    def finish(status: str, **cols: Any) -> None:
        sb.table(QUEUE_TABLE).update({"status": status, "finished_at": now_iso(), **cols}).eq(
            "id", row["id"]
        ).execute()

    try:
        # registry の今の ID を正とする（待ち箱に入った後で付け替わっていても古い方へ送らない）
        fid = flow_id_for_agent(str(row["agent_id"]))
        text = str(row["instructions"]).strip()
        if str(row.get("kind") or "edit") == "edit" and (not text or len(text) > MAX_CHARS):
            raise PasteStop(7, "修正文が空か長すぎます")
        if str(row.get("kind") or "edit") == "undo":
            ref = (
                sb.table(QUEUE_TABLE).select("result, status, flow_id").eq("id", row.get("ref_id")).limit(1).execute().data
                or []
            )
            if not ref or ref[0].get("status") != "sent" or not ref[0].get("result"):
                raise PasteStop(7, "取り消す対象の送信記録が見つかりません")
            if ref[0].get("flow_id") != fid:
                raise PasteStop(7, "取り消す対象のフローが今の登録と違います")
            target = json.loads(ref[0]["result"]).get("updatedAt_before")
            if not target:
                raise PasteStop(7, "送信前の更新日時が記録にありません")
            tab, _ = prepare(fid, need_assistant=False)
            result = undo_to(tab, fid, target, None)
        elif str(row.get("kind") or "edit") == "patch":
            ops = (row.get("ops") or {}).get("operations")
            result = direct_patch(fid, ops)
            if not result.get("verified"):
                print("結果:", result, flush=True)
                finish(
                    "error",
                    error=("計画と違う変更が起きたため元に戻しました" if result.get("rolled_back")
                           else "計画と違う変更が起き、自動では戻せませんでした。画面で確かめてください"),
                    result=json.dumps(result, ensure_ascii=False)[:4000],
                )
                return 11
        else:
            lock = bool((row.get("ops") or {}).get("lockStructure"))
            result = assistant_edit(fid, text, lock)
            if "rolled_back" in result:
                print("結果:", {k: v for k, v in result.items() if k != "reply"}, flush=True)
                finish(
                    "error",
                    error=("ノードか矢印が変わったため元に戻しました（lockStructure）" if result["rolled_back"]
                           else "ノードか矢印が変わり、自動では戻しきれませんでした。画面で確かめてください"),
                    result=json.dumps(result, ensure_ascii=False)[:4000],
                )
                return 12
    except dp.PatchError as e:
        print("計画の段階で止めました（何も変えていません）:", str(e))
        finish("error", error=("何も変えていません: " + str(e))[:500])
        return 13
    except PasteStop as e:
        print(str(e))
        finish("error", error=str(e)[:500])
        return e.code
    except Exception as e:  # osascript の失敗など
        print("失敗:", e)
        finish("error", error=str(e)[:500])
        return 1
    print("結果:", {k: v for k, v in result.items() if k != "reply"}, flush=True)
    finish("sent", result=json.dumps(result, ensure_ascii=False)[:4000])
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(description="FlowForge AIアシスタントへ修正文を入力（試作）")
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument("--create-file", help="Approved full-flow JSON; creates only an absent id")
    g.add_argument("--agent", help="社員番号（例: 311）")
    g.add_argument("--flow-id", help="flow_… を直接指定")
    g.add_argument("--queue-once", action="store_true", help="待ち箱から1件拾って送信し、結果を書き戻す")
    g.add_argument("--queue-list", action="store_true", help="待ち箱の直近10件を表示")
    g.add_argument("--queue-watch", action="store_true", help="待ち箱を見張り続ける（launchd 常駐用）")
    ap.add_argument("--text-file", help="修正文のファイル（UTF-8）")
    ap.add_argument("--check", action="store_true", help="持ち主かどうかと画面の状態だけ確かめる")
    ap.add_argument("--send", action="store_true", help="入力後に送信まで行う（既定は入力だけ）")
    ap.add_argument("--undo", type=int, metavar="N", help="「元に戻す」を N 回押す（1〜6）")
    ap.add_argument("--patch-file", help="直接編集の操作（JSON の配列）。AIアシスタントを通さない")
    ap.add_argument("--dry-run", action="store_true", help="--patch-file と併用: 計画だけ出して適用しない")
    args = ap.parse_args()

    if args.queue_list:
        return queue_list()
    if args.queue_once:
        return queue_once()
    if args.queue_watch:
        return queue_watch()

    # 手元の編集も、待ち箱の常駐・新規作成と同じロックの中で行う（同時に1つ）
    with edit_lock(MANUAL_LOCK_WAIT_SEC, "manual") as got:
        if not got:
            print("他の FlowForge 編集が処理中です（" + str(edit_lock_holder().get("holder")) + "）。終わってからやり直してください")
            return 15
        return _manual(args, ap)


def _manual(args: argparse.Namespace, ap: argparse.ArgumentParser) -> int:
    if args.create_file:
        try:
            result = direct_create(json.loads(Path(args.create_file).read_text()), dry_run=args.dry_run)
        except (dp.PatchError, PasteStop) as e:
            print(str(e))
            return 13
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0 if result.get("verified") or result.get("dry_run") else 11
    fid = args.flow_id or flow_id_for_agent(args.agent)
    text = ""
    if args.patch_file:
        ops = json.loads(Path(args.patch_file).read_text(encoding="utf-8"))
        try:
            result = direct_patch(fid, ops, dry_run=args.dry_run)
        except dp.PatchError as e:
            print("計画の段階で止めました（何も変えていません）:", str(e))
            return 13
        except PasteStop as e:
            print(str(e))
            return e.code
        print("結果:", json.dumps(result, ensure_ascii=False, indent=1))
        return 0 if result.get("verified") or result.get("dry_run") else 11
    if args.undo:
        if not 1 <= args.undo <= UNDO_MAX_PRESSES:
            ap.error(f"--undo は 1〜{UNDO_MAX_PRESSES}")
        try:
            tab, _ = prepare(fid, need_assistant=False)
            result = undo_to(tab, fid, None, args.undo)
        except PasteStop as e:
            print(str(e))
            return e.code
        print("結果:", result)
        return 0
    if not args.check:
        if not args.text_file:
            ap.error("--text-file が必要です（確認だけなら --check）")
        text = Path(args.text_file).read_text(encoding="utf-8").strip()
        if not text:
            raise SystemExit("修正文が空です")
        if len(text) > MAX_CHARS:
            raise SystemExit(f"修正文が長すぎます（{len(text)} 文字）。小分けにしてください")

    try:
        tab, owns = prepare(fid)
        if args.check:
            return 0
        fill(tab, text)
        if not args.send:
            print("送信はしていません（--send なし）。画面で文を確かめてください。")
            return 0
        result = send_and_wait(tab, fid, owns)
    except PasteStop as e:
        print(str(e))
        return e.code
    print("結果:", {k: v for k, v in result.items() if k != "reply"})
    print("AIアシスタントの返事:\n" + result["reply"])
    return 0


if __name__ == "__main__":
    sys.exit(main())
