// コミュニティの「融資情報1」「融資情報2（不動産会社提携ローン）」を AIナビの検索対象から外す（2026-12-09 第5回運営協議・松野さん決定）。
// DB の行は消さない。読む側（検索タブの一覧・Q&A の根拠集め）で除く。資金調達ほか他のトピック・講座動画の字幕は今までどおり。
// 融資情報を探す質問には、下の決まった文面だけを返す（言い換えない）。講座動画の中の融資の話は今までどおり字幕から答える。

// ---- 誰に効かせるか（12/9 松野さん「まだ全体適用は待って。目黒さんたちへ適用に」） ----
// 'admins' = 管理者の役割（admin・master_admin）を持つ人＝運営スタッフと松野さん。役割はサーバーが会員情報から決める（画面の申告は使わない）。
// 会員全員に広げる時は、この1行を 'all' にする（semantic-search・raimo-auth の再 deploy と Raimo 画面の公開で反映）。
export const LOAN_POLICY_STAGE: 'admins' | 'all' = 'admins';
const LOAN_POLICY_ROLES = ['admin', 'master_admin'];
/** この人に「融資情報1・2を外す・決まった答え・注意書き」を効かせるか。役割が分からなければ効かせない（今までどおり）。 */
export function loanPolicyFor(role: unknown, stage: 'admins' | 'all' = LOAN_POLICY_STAGE): boolean {
  return stage === 'all' || LOAN_POLICY_ROLES.includes(String(role ?? ''));
}

/** 外すトピック（comments.forum_category の値の先頭）。表記ゆれ（全角かっこ等）に備えて先頭一致で見る。 */
export const EXCLUDED_FORUM_CATEGORY_PREFIXES: ReadonlyArray<string> = ['融資情報1', '融資情報2'];

const normalizeCategory = (value: unknown) => String(value ?? '').normalize('NFKC').replace(/\s+/g, '').trim();

export function isExcludedForumCategory(value: unknown): boolean {
  const cat = normalizeCategory(value);
  return !!cat && EXCLUDED_FORUM_CATEGORY_PREFIXES.some((p) => cat.startsWith(p));
}

export function withoutExcludedForum<T extends { forum_category?: unknown }>(rows: T[]): T[] {
  return rows.filter((row) => !isExcludedForumCategory(row?.forum_category));
}

// ---- 融資情報を探す質問への答え ----
// 2段落目（持ち出し禁止）は運営がトーンを選んで差し替える可能性がある。差し替えはこの定数だけ変える。
export const LOAN_INFO_LEAK_NOTICE = '会の情報を会の外へ持ち出すことは禁止しています。持ち出された場合は、法的な対応も検討いたします。';

export const LOAN_INFO_EXCLUDED_ANSWER = [
  'コミュニティの「融資情報」は、神大家さん倶楽部の会員の皆さまだけで共有している大切な情報のため、AIナビの検索対象から外しています。最新の融資情報は、会員サイトのコミュニティで直接ご確認ください。',
  LOAN_INFO_LEAK_NOTICE,
  '講座動画の中で融資について話している箇所なら、お探しできます。',
].join('\n');

/** 回答AIが「融資情報を探す質問」と判断した時に出す印。サーバーが決まった文面に差し替える。 */
export const LOAN_INFO_MARKER = '[[LOAN_INFO_EXCLUDED]]';

export const LOAN_INFO_PROMPT_RULE =
  `11. 質問が、コミュニティに会員が投稿した最新の融資情報（どの銀行・金融機関がいくら・何%・何年で融資したか、今どこが貸してくれるか、金利が低い銀行はどこか など）を探すものなら、ほかの文章を書かず ${LOAN_INFO_MARKER} とだけ出力する。講座動画（セミナー）の中で融資について話している内容を聞かれた時や、融資の一般的な考え方・審査の準備などを聞かれた時は、この印を出さずに通常どおり答える。`;

// 講座動画・グルコンの中の話を聞いている時は、決まった文面を出さない（字幕から答える）。
const VIDEO_CONTEXT = /講座|動画|字幕|グルコン|セミナー|レッスン|授業|ウェビナー|話して|話され|解説|説明して|言って|言われ/;
const LOAN_WORD = /融資|ローン|借入|借り入れ|金利/;
const LENDER = /銀行|地銀|金融機関|信金|信用金庫|信組|信用組合|公庫|ノンバンク|どこ|どの/;
const RECENT = /最近|最新|直近|今月|先月|今週|先週|今年|いま|今の|現在|足元/;
const FIND = /教えて|知りたい|ある|あります|どこ|どの|一覧|まとめ|探して|出て|出た|通った|下り|降り|引け|貸して|貸す|低い|安い|良い|いい|おすすめ|ランキング/;

/** 融資情報（会員の融資事例・最新の金融機関の動き）を探す質問か。講座動画の中の融資の話を聞く質問は false。 */
export function isLoanInfoRequest(query: unknown): boolean {
  const q = String(query ?? '').normalize('NFKC').replace(/\s+/g, '');
  if (!q || VIDEO_CONTEXT.test(q)) return false;
  if (/融資情報|融資事例|融資実績|融資の事例|融資の実績|融資の情報|融資状況|融資の状況|融資動向|融資の動向/.test(q)) return true;
  if (!LOAN_WORD.test(q)) return false;
  // 例: 「最近の融資情報で金利が低い銀行は？」「今どこの銀行が融資してくれる？」「金利が低い金融機関は？」
  if (/(金利|利率)が?(の)?(低|安|良)/.test(q) && LENDER.test(q)) return true;
  if (/(どこ|どの)(の)?(銀行|金融機関|信金|信用金庫|信組)/.test(q) && /融資|貸|ローン|借/.test(q)) return true;
  if (RECENT.test(q) && LENDER.test(q) && FIND.test(q)) return true;
  return false;
}

/** 回答AIが印を出したら（または印を含んだら）、決まった文面に差し替える。 */
export function applyLoanInfoMarker(answer: string): { answer: string; excluded: boolean } {
  return String(answer || '').includes(LOAN_INFO_MARKER) ? { answer: LOAN_INFO_EXCLUDED_ANSWER, excluded: true } : { answer, excluded: false };
}
