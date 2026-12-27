#!/usr/bin/env python3
"""ライモAIスタジオのパンフレット作成（周辺MAP）の Step1〜4 に、用意済みの原稿を貼る。

既定では「ワークフローを完了」を押す前で止まる。完了はクレジットを使う可能性があるので、
本人の了承を取ってから --complete を付けて動かす。--complete なしでも、画面の入力欄は上書きする。
（周辺MAP の本線は Canva。このワークフローは記録・学習用。手順書は
「AI×周辺MAP/17_RaimoAIStudio_パンフレット手順_周辺MAP.md」）

前提: playwright と Chromium が入った Python。画面なし（headless）で動くので、画面のロック解除は不要。
      ネットとライモのログインは必要（--dry-run だけは、どれも不要）。

入力（原稿フォルダに 5 つ。物件名・住所が入るのでリポには置かない。架空の見本 config/raimo_pamphlet_example/）:
  step1_fields.json           Step1 の入力欄（欄の名前 → 文字。6 欄すべて必須）
  Step1_回答.md 〜 Step3_回答.md、Step4_レイアウト仕様書.md   各ステップの「AIから返ってきた回答」

出力:
  画面の写し（--out。既定 /tmp/raimo_pamphlet_fill。原稿の中身が写るので公開しない）
  標準出力に各ステップの結果（原稿・ログイン情報の中身は出さない）
  終了コード 0=成功、1=貼れない・押せない所があった（この時は --complete でも完了を押さない）、2=設定・原稿の不足

設定（環境変数 → .env.jarvis_private の順。JARVIS_STATE_DIR は環境変数だけ）:
  RAIMO_PORTAL_EMAIL / RAIMO_PORTAL_PASSWORD   ライモのログイン（必須）
  RAIMO_PAMPHLET_DIR   原稿フォルダ（任意。--content-dir が優先。既定 <状態フォルダ>/raimo_pamphlet）
  JARVIS_STATE_DIR     状態フォルダ（任意。既定 <リポ>/.jarvis_state）

実行例:
  python3 scripts/jarvis_raimo_pamphlet_fill.py --dry-run --content-dir config/raimo_pamphlet_example
  python3 scripts/jarvis_raimo_pamphlet_fill.py              # 完了の手前まで
  python3 scripts/jarvis_raimo_pamphlet_fill.py --complete   # 了承後
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from jarvis_personal_config import personal_value  # noqa: E402

REPO_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_OUT = Path("/tmp/raimo_pamphlet_fill")
FIELDS_FILE = "step1_fields.json"
ANSWER_FILES = ("Step1_回答.md", "Step2_回答.md", "Step3_回答.md", "Step4_レイアウト仕様書.md")
STEP1_LABELS = ("パンフレットの種類", "ページ数", "制作目的", "想定読者", "使用・配布シーン", "参考情報")
STEP_TABS = ("基本情報", "参考資料", "ページ構成", "レイアウト作成")


class ConfigError(Exception):
    """設定・原稿の不足。"""


def content_dir(arg: str | None = None) -> Path:
    raw = arg or personal_value("RAIMO_PAMPHLET_DIR")
    if raw:
        return Path(raw).expanduser()
    state = (os.environ.get("JARVIS_STATE_DIR") or "").strip()
    return (Path(state).expanduser() if state else REPO_ROOT / ".jarvis_state") / "raimo_pamphlet"


def load_content(folder: Path) -> tuple[dict[str, str], list[str]]:
    """原稿 5 つを読む。1 つでも欠け・空があれば、画面を開く前に止める。"""
    missing = [n for n in (FIELDS_FILE, *ANSWER_FILES) if not (folder / n).is_file()]
    if missing:
        raise ConfigError(f"原稿がありません: {', '.join(missing)}（場所 {folder}）")
    try:
        fields = json.loads((folder / FIELDS_FILE).read_text(encoding="utf-8"))
    except json.JSONDecodeError as e:
        raise ConfigError(f"{FIELDS_FILE} が JSON として読めません（{e.lineno} 行目）") from None
    if not isinstance(fields, dict):
        raise ConfigError(f"{FIELDS_FILE} は「欄の名前: 文字」の形にしてください")
    bad = [k for k in STEP1_LABELS if not isinstance(fields.get(k), str) or not fields[k].strip()]
    bad += [k for k in fields if k not in STEP1_LABELS]
    if bad:
        raise ConfigError(f"{FIELDS_FILE} の欄が空・文字以外・余分です: {', '.join(bad)}")
    answers = [(folder / n).read_text(encoding="utf-8") for n in ANSWER_FILES]
    empty = [n for n, text in zip(ANSWER_FILES, answers) if not text.strip()]
    if empty:
        raise ConfigError(f"原稿が空です: {', '.join(empty)}")
    return fields, answers


def login(page, email: str, password: str) -> None:
    page.goto("https://raimo.buzz/login", wait_until="domcontentloaded", timeout=120000)
    page.wait_for_timeout(2000)
    page.locator('input[type="email"],input[name="email"]').first.fill(email)
    page.locator('input[type="password"],input[name="password"]').first.fill(password)
    page.get_by_role("button", name=re.compile("ログイン")).first.click()
    page.wait_for_timeout(5000)


def open_studio_workflow(page):
    btn = page.get_by_role("button", name=re.compile("ライモAI ?スタジオ"))
    try:
        with page.context.expect_page(timeout=15000) as pop:
            btn.first.click()
        page = pop.value
        page.wait_for_load_state("domcontentloaded", timeout=60000)
    except Exception:
        btn.first.click()
    page.wait_for_timeout(4000)
    page.goto("https://movie.raimo.buzz/prompt-workflows/104", wait_until="domcontentloaded", timeout=120000)
    page.wait_for_timeout(5000)
    return page


def fill_labeled_textareas(page, mapping: dict[str, str]) -> dict:
    return page.evaluate(
        """(mapping)=>{
      const out={};
      const nodes=[...document.querySelectorAll('label,div,span,p,h3,h4')];
      for (const [label, value] of Object.entries(mapping)) {
        const lab = nodes.find(n => (n.innerText||'').trim() === label
          || ((n.innerText||'').trim().startsWith(label) && (n.innerText||'').length < label.length+6));
        let ta=null;
        if (lab) {
          let el=lab;
          for (let i=0;i<8 && el;i++) {
            ta = el.querySelector && el.querySelector('textarea');
            if (ta) break;
            const sib = el.nextElementSibling;
            if (sib) {
              ta = sib.matches && sib.matches('textarea') ? sib : sib.querySelector && sib.querySelector('textarea');
              if (ta) break;
            }
            el = el.parentElement;
          }
        }
        if (!ta) { out[label]='not-found'; continue; }
        const setter = Object.getOwnPropertyDescriptor(window.HTMLTextAreaElement.prototype, 'value').set;
        setter.call(ta, value);
        ta.dispatchEvent(new Event('input', {bubbles:true}));
        ta.dispatchEvent(new Event('change', {bubbles:true}));
        out[label]='ok:'+value.length;
      }
      return out;
    }""",
        mapping,
    )


def paste_ai_answer(page, text: str) -> str:
    return page.evaluate(
        """(text)=>{
      const tas=[...document.querySelectorAll('textarea')].filter(t=>{
        const r=t.getBoundingClientRect();
        return r.width>0 && r.height>0 && (t.placeholder||'').includes('AI');
      });
      const ta = tas[0] || [...document.querySelectorAll('textarea')].filter(t=>{
        const r=t.getBoundingClientRect(); return r.width>100 && r.height>80;
      }).slice(-1)[0];
      if(!ta) return 'no-textarea';
      const setter = Object.getOwnPropertyDescriptor(window.HTMLTextAreaElement.prototype, 'value').set;
      setter.call(ta, text);
      ta.dispatchEvent(new Event('input', {bubbles:true}));
      ta.dispatchEvent(new Event('change', {bubbles:true}));
      return 'ok:'+ta.value.length;
    }""",
        text,
    )


def click_text(page, label: str) -> str:
    return page.evaluate(
        """(label)=>{
      const vis=el=>{const r=el.getBoundingClientRect();return r.width>0&&r.height>0&&!!el.offsetParent;};
      const cands=[...document.querySelectorAll('button,a,[role=button],div,span')]
        .filter(vis).filter(el=>(el.innerText||'').includes(label))
        .filter(el=>el.querySelectorAll('*').length<20)
        .sort((a,b)=>(a.innerText||'').length-(b.innerText||'').length);
      if(!cands.length) return 'not-found';
      let el=cands[0];
      for(let i=0;i<4;i++){const r=el.getBoundingClientRect(); if(r.height>24&&r.width>40) break; if(el.parentElement) el=el.parentElement;}
      el.scrollIntoView({block:'center'}); el.click();
      return 'clicked';
    }""",
        label,
    )


def snap(page, out: Path, name: str) -> None:
    out.mkdir(parents=True, exist_ok=True)
    page.screenshot(path=str(out / f"{name}.png"), full_page=True)
    print(f"shot {name} url={page.url}")


def run_steps(page, fields: dict[str, str], answers: list[str], out: Path, complete: bool) -> int:
    """開いたワークフローに Step1〜4 を貼る。失敗が 1 つでもあれば完了は押さない。"""
    problems: list[str] = []

    def check(what: str, result: str, ok_prefix: str) -> None:
        print(f"{what}: {result}")
        if not result.startswith(ok_prefix):
            problems.append(what)

    snap(page, out, "10_open")
    for step, (tab, answer) in enumerate(zip(STEP_TABS, answers), start=1):
        check(f"open step{step}", click_text(page, tab), "clicked")
        page.wait_for_timeout(2000 if step == 1 else 1500)
        if step == 1:
            for label, result in fill_labeled_textareas(page, fields).items():
                check(f"fill step1 {label}", result, "ok:")
            page.wait_for_timeout(1500)
        check(f"paste step{step}", paste_ai_answer(page, answer), "ok:")
        snap(page, out, f"{(11, 13, 14, 15)[step - 1]}_step{step}_filled")
        if step < len(STEP_TABS):
            check(f"next step{step}", click_text(page, "次のステップへ"), "clicked")
            page.wait_for_timeout(3500)
            if step == 1:
                snap(page, out, "12_step2")

    if problems:
        print(f"STOPPED_WITH_PROBLEMS — 完了は押していません: {', '.join(problems)}")
        return 1
    if not complete:
        print("STOPPED_BEFORE_COMPLETE — awaiting user approval")
        print("Re-run with --complete after approval.")
        return 0
    check("complete", click_text(page, "ワークフローを完了"), "clicked")
    page.wait_for_timeout(8000)
    snap(page, out, "16_completed")
    if problems:
        print("NOT_COMPLETED — 「ワークフローを完了」が見つかりません")
        return 1
    print("COMPLETED")
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="ライモAIスタジオのパンフレット（周辺MAP）Step1〜4 に原稿を貼る")
    ap.add_argument("--content-dir", help="原稿フォルダ（既定: RAIMO_PAMPHLET_DIR → <状態フォルダ>/raimo_pamphlet）")
    ap.add_argument("--out", type=Path, default=DEFAULT_OUT, help=f"画面の写しの置き場（既定: {DEFAULT_OUT}）")
    ap.add_argument("--dry-run", action="store_true", help="原稿がそろっているかだけ見る（ログイン・画面操作なし）")
    ap.add_argument("--complete", action="store_true", help="最後に「ワークフローを完了」を押す（本人の了承後だけ）")
    args = ap.parse_args(argv)

    try:
        fields, answers = load_content(content_dir(args.content_dir))
        if args.dry_run:
            print(f"dry-run: 原稿 OK（Step1 の欄 {len(fields)}、回答の文字数 {[len(a) for a in answers]}）")
            return 0
        email = personal_value("RAIMO_PORTAL_EMAIL")
        password = personal_value("RAIMO_PORTAL_PASSWORD")
        if not email or not password:
            raise ConfigError("RAIMO_PORTAL_EMAIL / RAIMO_PORTAL_PASSWORD が未設定です")
    except ConfigError as e:
        print(f"設定エラー: {e}", file=sys.stderr)
        return 2

    # 原稿の点検（--dry-run）とテストは playwright なしで動かすため、ここで読む
    from playwright.sync_api import sync_playwright

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        page = browser.new_page(viewport={"width": 1500, "height": 1400})
        login(page, email, password)
        page = open_studio_workflow(page)
        code = run_steps(page, fields, answers, args.out, args.complete)
        browser.close()
    return code


if __name__ == "__main__":
    raise SystemExit(main())
