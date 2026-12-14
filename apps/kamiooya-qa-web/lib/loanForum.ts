// コミュニティの「融資情報1」「融資情報2（不動産会社提携ローン）」を AIナビのチャットの答えの根拠から外す（2026-12-09 第5回運営協議・松野さん決定）。
// 12/10 運営（目黒さん）「一旦はAで」: 検索タブのキーワード検索一覧には今までどおり出す（WeStudy のコミュニティ検索と同じ）。
// 「検索はできる。ただし AI で要約・一覧化はできないようにしている」。外すのはチャットの答え（semantic-search の根拠集め）と Raimo 側 AI 回答だけ。
// DB の行は消さない。資金調達ほか他のトピック・講座動画の字幕は今までどおり。
// 12/13 運営（目黒さん）依頼: 融資の質問は、成果報告を指定していなくても（「最新の融資情報を教えて」など）すべて成果報告など会員の事例から答え、
// 末尾に補足を1行だけ添える。決まった文面（チャットではお答えしていません…）はやめた。講座動画の中の融資の話は今までどおり字幕から答える。

// ---- 誰に効かせるか（12/9 松野さん「まだ全体適用は待って。目黒さんたちへ適用に」） ----
// 'admins' = 管理者の役割（admin・master_admin）を持つ人＝運営スタッフと松野さん。役割はサーバーが会員情報から決める（画面の申告は使わない）。
// 会員全員に広げる時は、この1行を 'all' にする（semantic-search・raimo-auth の再 deploy と Raimo 画面の公開で反映）。
// 12/10 A への直しも、まずこの 'admins'（運営・松野さん）で本番に出し、松野さんの確認の後に 'all' にする。
// 12/15 全員へ（12/14 23:05 目黒さん「全体にリリースお願いします」、12/15 松野さん了承）。
export const LOAN_POLICY_STAGE: 'admins' | 'all' = 'all';
const LOAN_POLICY_ROLES = ['admin', 'master_admin'];
/** この人に「チャットの根拠から融資情報1・2を外す・融資の質問に補足・注意書き」を効かせるか（検索タブの一覧は誰でも出す、12/10 A）。役割が分からなければ効かせない（今までどおり）。 */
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

// ---- 融資の質問への答え（12/13 目黒さん依頼） ----
// 成果報告など通常の検索（融資情報1・2は除く）から答え、末尾にこの1行を添える（文言は 12/14 松野さん決定）。差し替えはこの定数だけ変える。
export const LOAN_CASE_FOOTER = 'コミュニティの「融資情報」は、神大家さん倶楽部の会員の皆さまだけで共有している大切な情報のため、AIナビのチャットではお答えしていません。会員サイトのコミュニティでご確認ください。';
// 成果報告に該当する事例が無い時の答え（このあとに LOAN_CASE_FOOTER が付く）。
export const LOAN_CASE_NOT_FOUND = '該当する成果報告は見つかりませんでした。';

export const LOAN_INFO_PROMPT_RULE =
  `11. この質問は融資（金利・融資条件・融資してくれる金融機関など）についての質問です。参考情報の中の成果報告など会員の事例から、どの事例か分かる形で答える。参考情報に該当する事例が無ければ、ほかの文章を書かず「${LOAN_CASE_NOT_FOUND}」とだけ出力する。最新の融資情報の確認先の案内は書かない（画面側で1行添える）。`;

// 講座動画・グルコンの中の話を聞いている時は、融資の質問として扱わない（補足を付けず字幕から答える）。
const VIDEO_CONTEXT = /講座|動画|字幕|グルコン|セミナー|レッスン|授業|ウェビナー|話して|話され|解説|説明して|言って|言われ/;
const LOAN_WORD = /融資|ローン|借入|借り入れ|金利/;
const LENDER = /銀行|地銀|金融機関|信金|信用金庫|信組|信用組合|公庫|ノンバンク|どこ|どの/;
const RECENT = /最近|最新|直近|今月|先月|今週|先週|今年|いま|今の|現在|足元/;
// 「受けたい」「借りたい」「例えば」は事例を聞いていないので外す
const CASE = /事例|実例|実績|体験|経験|例(?!えば)|ケース|成果報告|(受け|受けられ|借り|借りられ|引け)た(?!い)|引いた/;
const TERMS = /融資条件|貸出条件|条件|金利|利率|融資期間|融資額|融資姿勢|スタンス/;
// 事例・体験の質問として末尾1行を添える対象（融資の語のほか、金利・融資条件・金融機関の語でもよい。12/11 目黒さん依頼）
const CASE_TOPIC = /融資|ローン|借入|借り入れ|金利|利率|融資条件|貸出条件|銀行|地銀|金融機関|信金|信用金庫|信組|信用組合|公庫|ノンバンク/;
// コミュニティの「融資情報」そのもの（融資情報1・2の投稿）を名指ししている
const LOAN_INFO_ITSELF = /融資情報|融資の情報/;
const FIND = /教えて|知りたい|ある|あります|どこ|どの|一覧|まとめ|探して|出て|出た|通った|下り|降り|引け|貸して|貸す|低い|安い|良い|いい|おすすめ|ランキング/;

const normalizeQuery = (query: unknown) => String(query ?? '').normalize('NFKC').replace(/\s+/g, '');

/** "最新の融資情報そのもの"を求める質問か（12/13 からは答え方は事例と同じ。分類として残す）。
 *  例: 「最近の融資情報で金利が低い銀行は？」「最新の融資情報を一覧化して」「○○銀行の最新の融資条件・金利は？」
 *  事例・体験・成果報告を材料に求める質問（「○○銀行の融資事例を調べて」「最新の成果報告から、○○銀行の金利情報を出して」）は、
 *  「最新」「金利」が付いていても false（12/11 目黒さん依頼。12/10 は「最新」付きの事例を決まった答えにしていた）。
 *  講座動画の中の融資の話を聞く質問は false。 */
export function isLoanInfoRequest(query: unknown): boolean {
  const q = normalizeQuery(query);
  if (!q || VIDEO_CONTEXT.test(q)) return false;
  const recent = RECENT.test(q);
  // 12/11 目黒さん依頼: 「成果報告から」「事例」「実績」など成果報告を材料に指定している質問は、「最新」「金利」「融資条件」が
  // 付いていても事例として扱う（例:「最新の成果報告から、○○銀行の金利情報を出して」）。12/13 からは答え方はどちらも同じ（事例から＋補足）。
  // ただし成果報告を名指しせずに「融資情報」そのもの（融資情報1・2の投稿）を求めている時は最新の融資情報の分類。
  if (CASE.test(q)) return LOAN_INFO_ITSELF.test(q) && !/成果報告/.test(q);
  if (/融資情報|融資の情報|融資状況|融資の状況|融資動向|融資の動向/.test(q)) return true;
  if (!LOAN_WORD.test(q) && !/融資条件|貸出条件/.test(q)) return false;
  // 例: 「最近の融資情報で金利が低い銀行は？」「今どこの銀行が融資してくれる？」「金利が低い金融機関は？」
  if (/(金利|利率)が?(の)?(低|安|良)/.test(q) && LENDER.test(q)) return true;
  if (/(どこ|どの)(の)?(銀行|金融機関|信金|信用金庫|信組)/.test(q) && /融資|貸|ローン|借/.test(q)) return true;
  // 例: 「○○銀行の最新の融資条件・金利は？」
  if (recent && LENDER.test(q) && TERMS.test(q)) return true;
  if (recent && LENDER.test(q) && FIND.test(q)) return true;
  return false;
}

/** 融資の事例・体験を聞く質問か。最新の融資情報を求める質問は false。 */
export function isLoanCaseRequest(query: unknown): boolean {
  const q = normalizeQuery(query);
  if (!q || VIDEO_CONTEXT.test(q) || isLoanInfoRequest(q)) return false;
  return CASE_TOPIC.test(q) && CASE.test(q);
}

/** 融資の質問か（成果報告など事例から答え、末尾に LOAN_CASE_FOOTER を添える。12/13）。講座動画の中の話は false。 */
export function isLoanQuestion(query: unknown): boolean {
  return isLoanInfoRequest(query) || isLoanCaseRequest(query);
}

/** 融資の答えを整える: 空・確証なしの時は「該当する成果報告は見つかりませんでした」にし、末尾に1行を添える（すでにあれば足さない）。 */
export function withLoanCaseFooter(answer: string, notFound = false): string {
  let body = String(answer || '').trim();
  if (notFound || !body) body = LOAN_CASE_NOT_FOUND;
  if (body.includes(LOAN_CASE_FOOTER)) return body;
  return `${body}\n\n${LOAN_CASE_FOOTER}`;
}
