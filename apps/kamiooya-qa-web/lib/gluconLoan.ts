// グルコンの融資情報を、運営の「グルコン融資情報一覧」と同じ列の表で答える（スイッチ glucon_loan_table、2026-12-09 松野さん）。
// 材料: その月のグルコン動画の「融資情報」の部分の字幕（時刻は動画全体の時刻）。
// 12/9 第5回運営協議: フォーラム「融資情報1・2」は AIナビの根拠に使わない（lib/loanForum.ts）。投稿を渡す仕組みは残すが、今は渡さない（posts は空）。
// AI に渡すのは本文だけ（投稿者名は渡さない）。表から会員の名前・会員番号を消してから返す。

export const GLUCON_COURSE = '神大家4.グルコン';
export const GLUCON_LOAN_COLUMNS = ['区分', '金融機関', '融資額', '金利', '融資期間', '融資分類', '補足', 'グルコン動画の時刻'];
export const GLUCON_LOAN_NOTICE = [
  '資料内の記載を基に整理。審査・ヒアリング情報を含むため、実際の条件は個別確認が必要です。',
  '会員限定資料につき、外部への共有・転載・配布はお控えください。金融機関や他社との交渉材料として使用することは絶対に禁止です。',
];
const SECTION_MAX_SEC = 45 * 60;
const SECTION_MAX_CHUNKS = 32;
const SECTION_SCAN_WINDOW = 10;
const SECTION_MIN_SCORE = 5;
const POST_LIMIT = 40;
const POST_CHARS = 600;

export type GluconRequest = { year: number | null; month: number | null; relative: 'latest' | 'previous' | null };
export type GluconVideo = { id: number; title: string; date: string; lessonUrl: string; sourceKey: string };
export type TranscriptChunk = { chunk_key: string; source_id: number; start_sec: number | null; end_sec: number | null; content: string };
export type LoanPost = { comment_id: string; posted_at: string; content: string };

/** 「2026年11月のグルコンの融資情報を一覧にして」なら月を返す。グルコンの融資の一覧・表を求める質問でなければ null。 */
export function gluconLoanRequest(query: string): GluconRequest | null {
  const s = String(query || '').normalize('NFKC');
  if (!/グルコン|グループコンサル/.test(s) || !/融資/.test(s) || !/一覧|表|まとめ|リスト|とりまとめ|整理/.test(s)) return null;
  const ym = s.match(/(20\d{2})\s*年\s*(1[0-2]|0?[1-9])\s*月/) || s.match(/(20\d{2})[\/\-.](1[0-2]|0?[1-9])(?!\d)/);
  if (ym) return { year: Number(ym[1]), month: Number(ym[2]), relative: null };
  const m = s.match(/(?<!\d)(1[0-2]|0?[1-9])\s*月/);
  if (m) return { year: null, month: Number(m[1]), relative: null };
  if (/先月|前月|前回/.test(s)) return { year: null, month: null, relative: 'previous' };
  return { year: null, month: null, relative: 'latest' };
}

function metaOf(row: Record<string, unknown>): Record<string, unknown> {
  let meta = row.meta_json as unknown;
  if (typeof meta === 'string') { try { meta = JSON.parse(meta); } catch { meta = {}; } }
  return meta && typeof meta === 'object' ? meta as Record<string, unknown> : {};
}

/** グルコンの日付（YYYY-MM-DD）。レッスンの slug（lesson-20261129_groupconsulting）か題名（2026年11月29日グルコン）から読む。 */
export function gluconDate(row: Record<string, unknown>): string {
  const meta = metaOf(row);
  const slug = String(meta.lesson_slug || meta.lesson_url || '');
  const a = slug.match(/lesson-(20\d{2})(\d{2})(\d{2})_groupconsult/);
  if (a) return `${a[1]}-${a[2]}-${a[3]}`;
  const b = String(row.title || '').normalize('NFKC').match(/(20\d{2})年(\d{1,2})月(\d{1,2})日/);
  return b ? `${b[1]}-${b[2].padStart(2, '0')}-${b[3].padStart(2, '0')}` : '';
}

export function gluconVideos(rows: Array<Record<string, unknown>>): GluconVideo[] {
  return rows.map((row) => {
    const meta = metaOf(row);
    const lessonUrl = /^https:\/\/westudy\.co\.jp\/lesson\//.test(String(meta.lesson_url || '')) ? String(meta.lesson_url) : '';
    return { id: Number(row.id), title: String(row.title || ''), date: gluconDate(row), lessonUrl, sourceKey: String(row.source_key || '') };
  }).filter((v) => v.id && v.date).sort((a, b) => a.date.localeCompare(b.date) || a.id - b.id);
}

/** 聞かれた月のグルコン（同じ日の動画は全部）と、その前のグルコンの日付（投稿の期間の始まり）を選ぶ。 */
export function pickGluconMonth(videos: GluconVideo[], req: GluconRequest, today: string): { videos: GluconVideo[]; previousDate: string } {
  const past = videos.filter((v) => v.date <= today);
  const dates = Array.from(new Set(past.map((v) => v.date))).sort();
  let date = '';
  if (req.month) {
    const mm = String(req.month).padStart(2, '0');
    const hits = dates.filter((d) => d.slice(5, 7) === mm && (!req.year || d.slice(0, 4) === String(req.year)));
    date = hits[hits.length - 1] || '';
  } else if (req.relative === 'previous') {
    const cur = today.slice(0, 7);
    const before = dates.filter((d) => d.slice(0, 7) < cur);
    date = before[before.length - 1] || '';
  } else {
    date = dates[dates.length - 1] || '';
  }
  if (!date) return { videos: [], previousDate: '' };
  const idx = dates.indexOf(date);
  return { videos: past.filter((v) => v.date === date), previousDate: idx > 0 ? dates[idx - 1] : '' };
}

// 金融機関の名前（字幕の聞き間違い「公庫ウ」「LSレンドエフ」も拾う）
const BANK_RE = /(日本政策金融公庫|公庫|オリックス|静銀|静岡銀行|auじぶん|じぶん銀行|AGビジネスサポート|AG|LSレンドエフ|L&F|エルアンドエフ|出光|セゾン|楽天銀行|スルガ|SBJ|オリコ|ジャックス|関西みらい|滋賀銀|[一-龯ァ-ヶA-Za-z]{1,8}(?:銀行|信金|信用金庫|信組|信用組合))/g;
export function bankNames(text: string): string[] {
  return Array.from(new Set((String(text || '').normalize('NFKC').match(BANK_RE) || []).map((b) => b.trim())));
}
function bankHits(text: string): number {
  return (String(text || '').normalize('NFKC').match(BANK_RE) || []).length;
}

/** 字幕から「融資情報」の部分を探す。「融資情報」と言った所のうち、その後に金融機関の名前が多く出る所から始め、45分・32片まで。 */
export function loanSection(chunks: TranscriptChunk[]): { chunks: TranscriptChunk[]; score: number } {
  const rows = chunks.slice().sort((a, b) => (a.start_sec ?? 0) - (b.start_sec ?? 0));
  if (!rows.length) return { chunks: [], score: 0 };
  const hits = rows.map((r) => bankHits(r.content));
  const windowScore = (i: number) => hits.slice(i, i + SECTION_SCAN_WINDOW).reduce((a, b) => a + b, 0);
  let best = -1, bestScore = 0;
  rows.forEach((r, i) => {
    if (!/融資情報|融資の情報/.test(String(r.content || ''))) return;
    const s = windowScore(i);
    if (s > bestScore) { best = i; bestScore = s; }
  });
  if (best < 0) {
    rows.forEach((_, i) => { const s = windowScore(i); if (s > bestScore) { best = i; bestScore = s; } });
  }
  if (best < 0 || bestScore < SECTION_MIN_SCORE) return { chunks: [], score: bestScore };
  const start = rows[best].start_sec ?? 0;
  const out: TranscriptChunk[] = [];
  let quiet = 0;
  for (let i = best; i < rows.length && out.length < SECTION_MAX_CHUNKS; i++) {
    if ((rows[i].start_sec ?? 0) - start > SECTION_MAX_SEC) break;
    quiet = hits[i] ? 0 : quiet + 1;
    if (quiet >= 6 && out.length >= 8) break;
    out.push(rows[i]);
  }
  return { chunks: out, score: bestScore };
}

/** 秒 → 動画全体の時刻（1:12:11 / 12:05） */
export function formatHms(value: number | null): string {
  const t = Math.max(0, Math.floor(Number(value) || 0));
  const h = Math.floor(t / 3600), m = Math.floor((t % 3600) / 60), s = t % 60;
  return h ? `${h}:${String(m).padStart(2, '0')}:${String(s).padStart(2, '0')}` : `${m}:${String(s).padStart(2, '0')}`;
}

/** 字幕の金融機関名に合う投稿を優先し、金額・金利・期間の数字がある投稿を上に、最大40件。 */
export function pickLoanPosts(posts: LoanPost[], banks: string[]): LoanPost[] {
  const number = /(\d[\d,.]*\s*(?:万|億|%|％|年))/;
  return posts.map((p, i) => {
    const text = String(p.content || '').normalize('NFKC');
    const bankScore = banks.filter((b) => b.length >= 2 && text.includes(b)).length;
    return { p, i, score: bankScore * 2 + (number.test(text) ? 1 : 0) };
  }).filter((x) => x.score > 0 && String(x.p.content || '').trim())
    .sort((a, b) => b.score - a.score || a.i - b.i).slice(0, POST_LIMIT)
    .sort((a, b) => String(a.p.posted_at).localeCompare(String(b.p.posted_at))).map((x) => x.p);
}

const NAME_KEEP = /^(大家|皆|業者|管理会社|不動産屋|オーナー|お客|担当者|担当|銀行員|社長|支店長|営業|融資担当)$/;
/** 表の行から会員番号つきの名前・「〇〇さん」「〇〇氏」などを消す（金融機関の名前は残す）。 */
export function stripMemberNames(text: string): string {
  return String(text || '').split('\n').map((line) => {
    if (!line.trim().startsWith('|')) return line;
    return line
      .replace(/(?:会員番号|No\.?|ナンバー)\s*\d{2,5}/g, '')
      .replace(/\d{3,5}\s*[一-龯ァ-ヶー]{1,8}(?:さん|氏|様|さま|くん|ちゃん)/g, '会員')
      // 12/9 本番確認で「〇〇氏」が残った。氏・様なども消す。金融機関名だけの時（静銀さん）は残す
      .replace(/([一-龯ァ-ヶー]{1,6})(?:さん|氏|様|さま|くん|ちゃん)/g, (all, name: string) => (NAME_KEEP.test(name) || bankNames(name).join('') === name ? all : '会員'))
      .replace(/(会員[、・/\s]*){2,}/g, '会員');
  }).join('\n');
}

export function buildGluconLoanPrompt(month: string, videos: GluconVideo[], sections: Array<{ video: GluconVideo; chunks: TranscriptChunk[] }>, posts: LoanPost[], period: string): string {
  const multi = sections.length > 1;
  const transcript = sections.flatMap(({ video, chunks }, vi) => chunks.map((c) =>
    `[字幕${multi ? ` ${vi + 1}本目` : ''} ${formatHms(c.start_sec)}] ${String(c.content || '').replace(/\s+/g, ' ').trim()}`));
  const forum = posts.map((p, i) => `[投稿${i + 1}] 日付=${String(p.posted_at).slice(0, 10)}\n${String(p.content || '').replace(/\s+/g, ' ').trim().slice(0, POST_CHARS)}`);
  return [
    `あなたは神・大家さん倶楽部の運営スタッフです。${month}のグルコン（グループコンサル）で取り上げた融資情報を、会員向けの一覧表にまとめます。`,
    posts.length
      ? '材料は (A) グルコン動画の「融資情報」の部分の自動字幕（[字幕 時刻] の時刻は動画全体の時刻）と、(B) 同じ期間のフォーラム「最新融資情報1」への会員の投稿です。'
      : '材料は (A) グルコン動画の「融資情報」の部分の自動字幕（[字幕 時刻] の時刻は動画全体の時刻）だけです。',
    '',
    '【作り方】',
    '1. 行は (A) の字幕で取り上げた融資情報ごとに1行。字幕で触れていない投稿だけの情報は行にしない。',
    posts.length
      ? '2. 字幕では金額・金利・期間を省略していることが多い。同じ金融機関・同じ地域や物件の話の投稿が (B) にあれば、その投稿の数字で埋める。合う投稿が無い値は「記載なし」と書く。推測で数字を作らない。'
      : '2. 字幕で触れていない値は「記載なし」と書く。推測で数字を作らない。',
    '3. 列は次の8つで、この順のMarkdownの表1つだけを出力する。表の前後に文章・見出し・注意書きを書かない（見出しと注意書きは画面側で付ける）。',
    `   | ${GLUCON_LOAN_COLUMNS.join(' | ')} |`,
    '4. 区分: 公庫・オリックス・静銀・auじぶん・AG・L&F・セゾン など短い呼び名。金融機関: 正式名＋分かれば支店名（例: 日本政策金融公庫 渋谷支店）。融資額は「9,880万円」のように万円で、実際の融資・事例・最低借入の金額だけを書く。承認枠・上限・年収倍率は融資額に入れず補足に書く。金利は「2.7%」。融資期間は「35年」。',
    '5. 融資分類: 物件本体／リフォーム／運転資金／共同担保／諸費用 など。補足: 都道府県・市区までの地域、物件の種類（新築木造9戸 など）、融資比率、審査やヒアリングで分かったことを1〜2文で。',
    `6. グルコン動画の時刻: その話が始まる [字幕 ...] の時刻をそのまま書く（例 4:58:29）。${multi ? '動画が2本あるので「2本目 1:12:11」のように何本目かを付ける。' : ''}`,
    '7. 会員の名前（〇〇さん・〇〇氏も）・会員番号・物件名・番地は表に書かない（地域は市区町村まで）。「会員の事例」のように書く。',
    '8. 字幕は自動文字起こしのため誤変換がある（例: 公庫ウ→公庫、LSレンドエフ→L&F、高校→公庫、有志→融資）。文脈から明らかな語は正しい表記に直す。',
    '9. 字幕の順（時刻の順）に並べる。',
    '',
    `(A) グルコン動画の字幕（${videos.map((v) => v.title.replace(/[（(]動画\s*\d+[）)]/g, '').trim()).join(' / ')}）`,
    ...transcript,
    ...(posts.length ? ['', `(B) フォーラム「最新融資情報1」の投稿（${period}）`, ...forum] : []),
  ].join('\n');
}

/** 回答の全文: 見出し＋注意書き（固定）＋AIの表＋作り方の一言。 */
export function gluconLoanAnswer(month: string, table: string, videos: GluconVideo[], period: string, postCount: number, truncated = false): string {
  const body = stripMemberNames(String(table || '').trim().replace(/^```(?:markdown)?\s*|\s*```$/g, ''));
  // 途中で切れた時は、書きかけの最後の行を落とす
  const rows = body.split('\n');
  if (truncated && rows.length && !rows[rows.length - 1].trim().endsWith('|')) rows.pop();
  const shown = rows.join('\n');
  const link = videos.find((v) => v.lessonUrl);
  return [
    `## ${month} グルコン融資情報一覧`,
    '',
    ...GLUCON_LOAN_NOTICE.map((n) => `> ${n}`),
    '',
    shown,
    ...(truncated ? ['', '※ 表が長く、途中で切れました。時期や金融機関を絞って聞き直してください。'] : []),
    '',
    (postCount
      ? `※ グルコン動画の字幕（時刻は動画全体の時刻）と、フォーラム「最新融資情報1」の投稿（${period}・${postCount}件）をもとにAIが整理しました。字幕・投稿に無い値は「記載なし」です。`
      : '※ グルコン動画の字幕（時刻は動画全体の時刻）をもとにAIが整理しました。字幕に無い値は「記載なし」です。') + `${link ? `\n動画: [${month}のグルコン](${link.lessonUrl})` : ''}`,
  ].join('\n');
}

export function monthLabel(date: string): string {
  return `${Number(date.slice(0, 4))}年${Number(date.slice(5, 7))}月`;
}

/** 投稿の期間: 前回のグルコンの翌日〜今回のグルコンの前日（前回が無ければ35日前から）。JST の日付。 */
export function postPeriod(date: string, previousDate: string): { from: string; to: string } {
  const d = new Date(date + 'T00:00:00+09:00');
  const from = previousDate ? new Date(previousDate + 'T00:00:00+09:00') : new Date(d.getTime() - 36 * 86400000);
  return { from: new Date(from.getTime() + 86400000).toISOString(), to: d.toISOString() };
}

function jstDate(iso: string, shiftDays = 0): string {
  const t = new Date(iso).getTime() + 9 * 3600000 + shiftDays * 86400000;
  return new Date(t).toISOString().slice(0, 10);
}
/** 期間の表示（2026-10-26〜2026-11-28）。 */
export function periodLabel(range: { from: string; to: string }): string {
  return `${jstDate(range.from)}〜${jstDate(range.to, -1)}`;
}
