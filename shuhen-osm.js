// 周辺MAP 叩き台（OpenStreetMap版）
// 構成案B: AI（ネタ出し・実在確認）は会員のチャット、ここは「表 → 地図・番号ピン・一覧・徒歩分 → A4」だけを担う。
// 2026-12-03: 地図の土台を OpenFreeMap（OSM のベクトルデータ・商用可・キー不要）の文字なし表示に変更。
// 公式タイル（tile.openstreetmap.org）と Overpass 本家は使わない。共通部品は shuhen-osm-core.js。
const CONFIG = {
    walkMaxMinutes: 25, // これより遠い徒歩の施設は別の場所に当たったとみなす
    credit: ShuhenOsm.CORE.creditLong,
};

const SAMPLE = {
    name: 'Grandole志賀本通',
    addr: '愛知県名古屋市北区長田町4丁目69番地5',
    area: '名城線と瀬戸線に挟まれた生活至便な立地。平日は栄へスマート通勤、休日はSAKUMACHI商店街でカフェ巡りを楽しめる街です。',
    table: [
        '| 掲載 | 区分 | 施設名 | 種類 | 住所・目印 | 吹き出し | 確認 |',
        '| --- | --- | --- | --- | --- | --- | --- |',
        '| ○ | 徒歩 | 志賀本通駅 | 駅 | 名古屋市北区 地下鉄名城線 | 栄まで地下鉄で直通。通勤に使いやすい駅です | 確認済み |',
        '| ○ | 徒歩 | 尼ヶ坂駅 | 駅 | 名古屋市北区 名鉄瀬戸線 | 高架下のSAKUMACHI商店街の最寄り駅です | 確認済み |',
        '| ○ | 徒歩 | ナフコトミダ 杉栄店 | スーパー | 名古屋市北区杉栄町 | 徒歩3分で大抵の買い物が済みます | 確認済み |',
        '| ○ | 徒歩 | ドラッグスギヤマ 杉栄店 | ドラッグストア | 名古屋市北区杉栄町 | 日用品やコスメがすぐ揃います | 確認済み |',
        '| ○ | 徒歩 | つばめパン&Milk | パン屋 | 名古屋市北区 尼ヶ坂駅高架下 | ふわもち食パンのモーニングが人気です | 確認済み |',
        '| ○ | 徒歩 | Cafe de Lyon Palette | カフェ | 名古屋市北区 SAKUMACHI商店街 | 旬のフルーツを使ったパフェが楽しめます | 確認済み |',
        '| ○ | 徒歩 | つけそば 神宮寺 | 飲食店 | 名古屋市北区若葉通 | 仕事帰りに寄れる、評判のつけそば店です | 確認済み |',
        '| ○ | 徒歩 | 名古屋市北区役所 | 役所 | 名古屋市北区清水4丁目 | 各種手続きはこちらで | 確認済み |',
        '| ○ | 吹き出し | | | | 朝は駅前でモーニング、帰りはナフコで買い物 |  |',
        '| ○ | 吹き出し | | | | 休日は高架下の商店街でカフェ巡り |  |',
    ].join('\n'),
};

let editMap = null;
let markers = [];
let property = null; // {name, lat, lng}
let propertyAddr = '';
let rows = []; // {no, kind:'walk'|'car', name, type, hint, note, lat, lng, approx, minutes, minutesApprox, route}
let bubbles = [];
let sheetDataUrl = null;
let lastSnap = null;

const $ = id => document.getElementById(id);
const sleep = ms => new Promise(r => setTimeout(r, ms));
const setStatus = text => { $('status').textContent = text; };
const esc = s => String(s ?? '').replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));

// ---------- 表の読み取り ----------

function splitRow(line) {
    if (line.includes('|')) {
        return line.replace(/^\s*\|/, '').replace(/\|\s*$/, '').split('|').map(s => s.trim());
    }
    return line.split('\t').map(s => s.trim());
}

function parseTable(text) {
    const lines = text.split(/\r?\n/).filter(l => l.includes('|') || l.includes('\t'));
    const headerIdx = lines.findIndex(l => /施設名/.test(l));
    if (headerIdx < 0) throw new Error('表の見出し行（「施設名」を含む行）が見つかりません。');
    const head = splitRow(lines[headerIdx]);
    const col = re => head.findIndex(h => re.test(h));
    const c = {
        kind: col(/区分|徒歩|車/),
        name: col(/施設名|名称/),
        type: col(/種類|カテゴリ|ジャンル/),
        hint: col(/住所|目印|場所/),
        note: col(/吹き出し|コメント|一言/),
        keep: col(/掲載|載せる|○×/),
        check: col(/^確認/),
    };
    const out = [];
    const extra = [];
    for (const line of lines.slice(headerIdx + 1)) {
        const cells = splitRow(line);
        if (cells.every(s => /^:?-{2,}:?$/.test(s) || s === '')) continue;
        const get = i => (i >= 0 ? (cells[i] || '') : '');
        const kindText = get(c.kind);
        const note = get(c.note);
        if (/吹き出し/.test(kindText)) { if (note) extra.push(note); continue; }
        const name = get(c.name);
        if (!name) continue;
        if (/^[×✕xX]/.test(get(c.keep).trim())) continue; // ③で「載せない」にした行
        out.push({ kind: /車/.test(kindText) ? 'car' : 'walk', name, type: get(c.type), hint: get(c.hint), note, unchecked: /要確認/.test(get(c.check)) });
    }
    if (!out.length) throw new Error('施設の行が読み取れませんでした。');
    return { facilities: out, bubbles: extra };
}

// ---------- 住所・施設の位置 ----------

const nominatim = (q, box) => ShuhenOsm.nominatim(q, box);

// OSMは「杉栄町二丁目」のように漢数字で持っていることが多い
const KANJI_NUM = ['', '一', '二', '三', '四', '五', '六', '七', '八', '九', '十'];
function chomeToKanji(s) {
    return s.replace(/([0-9０-９]+)丁目/g, (m, d) => {
        const n = Number(d.replace(/[０-９]/g, c => String.fromCharCode(c.charCodeAt(0) - 0xFEE0)));
        if (!n || n > 29) return m;
        return (n >= 20 ? KANJI_NUM[Math.floor(n / 10)] + '十' : n >= 10 ? '十' : '') + KANJI_NUM[n % 10] + '丁目';
    });
}

// 日本の住所は番地まで入れると見つからないことが多いので、後ろから削って探す
function addressVariants(addr) {
    const a = addr.replace(/\s+/g, '');
    const v = [a];
    const cuts = [/(\d+|[０-９]+)番地?(\d+|[０-９]+)?(号)?$/, /(\d+|[０-９]+)(番地?|-|－).*$/, /(\d+|[０-９一二三四五六七八九十]+)丁目.*$/];
    let cur = a;
    for (const re of cuts) {
        const next = cur.replace(re, '');
        if (next && next !== cur) { v.push(next); cur = next; }
    }
    return [...new Set(v.flatMap(x => [x, chomeToKanji(x)]))];
}

async function locateProperty(addr) {
    const gsi = await ShuhenOsm.gsiAddress(addr); // 国土地理院（地番まで当たりやすい）
    if (gsi) return { ...gsi, approx: false };
    for (const q of addressVariants(addr)) {
        const hit = await nominatim(q);
        if (hit) return { ...hit, approx: q !== addressVariants(addr)[0] };
    }
    return null;
}

// AIは「地下鉄名城線 志賀本通駅」のように路線名を前に付けがちだが、OSMの駅名は「志賀本通」だけ
function stripLine(name) {
    return name.replace(/^.*?線\s*[「『]?(?=\S+駅)/, '').replace(/[」』]/g, '').trim();
}

// 目印の「杉栄町2-48」「長田町4-66-2」は番地まで入っていてOSMで引けないので「杉栄町二丁目」にする。
// 「若葉通沿い」「志賀本通駅の近く（瑠璃光町）」のような文は、括弧の中の町名や「〜沿い」の前を使う
function hintVariants(hint) {
    if (!hint) return [];
    const h = hint.replace(/\s+/g, '');
    const inParen = (h.match(/[（(]([^）)]+)[）)]/) || [])[1];
    const parts = [inParen, h.replace(/[（(][^）)]*[）)]/g, '')].filter(Boolean).flatMap(x => x.split(/[・、,，／/]/));
    const towns = [];
    for (const part of parts) {
        let t = part.replace(/^(.*?[^\d０-９\-－])([0-9０-９]+)[-－][0-9０-９]+([-－][0-9０-９]+)?.*$/, '$1$2丁目');
        let prev;
        do { prev = t; t = t.replace(/(交差点|付近|周辺|沿い|方面|の近く|近く|の駅前|駅前|エリア|出口|前)$/, ''); } while (t !== prev);
        // 町名・通り名・駅名らしいものだけ使う（「24時間営業の情報あり」のような説明文は捨てる）
        if (t.length >= 2 && /(町|通|丁目|駅|条|区|市|村)$/.test(t)) towns.push(chomeToKanji(t));
    }
    // 町名だけだと同じ名前の町がほかの市にもあるので、物件の「名古屋市北区」を前に付けた形から試す
    const area = (propertyAddr.match(/^(.*?[都道府県])?(.*?市)?(.*?区)?/) || [''])[0].replace(/^.*?[都道府県]/, '');
    return [...new Set(towns.flatMap(t => (area && !/[市区]/.test(t) ? [area + t, t] : [t])))];
}

async function locateFacility(row) {
    const km = row.kind === 'car' ? 15 : 2.5;
    const box = ShuhenOsm.boxAround(property.lat, property.lng, km);
    const name = stripLine(row.name);
    const plain = name.split(/\s*[&＆・／/(（【]/)[0].trim();
    const tries = [[name, box], [`${name} ${row.hint}`, box], [name.replace(/\s+/g, ''), box]];
    if (name !== row.name) tries.unshift([row.name, box]);
    if (plain && plain !== name) tries.push([plain, box]);
    // 駅は「志賀本通駅」より「志賀本通」で入っていることが多い
    if (/駅$/.test(name)) tries.push([name.replace(/駅$/, ''), box]);
    for (const [q, b] of tries) {
        const hit = await nominatim(q, b);
        if (hit) return { ...hit, approx: false };
    }
    for (const q of hintVariants(row.hint).slice(0, 4)) {
        const hit = await nominatim(q, box);
        if (hit) return { ...hit, approx: true };
    }
    return null;
}

// ---------- 徒歩分・車の分 ----------

const haversine = ShuhenOsm.haversine;

async function measure(row) {
    const r = await ShuhenOsm.route(property, row, row.kind);
    row.route = r.path ? r.path.map(p => [p.lat, p.lng]) : null;
    row.meters = r.meters;
    row.minutes = r.minutes;
    row.minutesApprox = r.approx;
    markTooFar(row);
}

// 紙面に出す分数: 「表示する分数」の欄（本人が決めた値）を優先、空なら測った値。分数なしにもできる
const minuteText = r => ShuhenOsm.displayMinutes(r);

// 目印からの推定などで同じ地点に複数のピンが落ちたら、まわりに円く並べ直す（約30m）
function spreadDuplicates() {
    const groups = new Map();
    for (const r of rows) {
        if (r.lat == null) continue;
        const key = `${r.lat.toFixed(4)},${r.lng.toFixed(4)}`;
        if (!groups.has(key)) groups.set(key, []);
        groups.get(key).push(r);
    }
    for (const g of groups.values()) {
        if (g.length < 2) continue;
        const dLat = 30 / 111000, dLng = 30 / (111000 * Math.cos(g[0].lat * Math.PI / 180));
        g.forEach((r, i) => {
            const a = (2 * Math.PI * i) / g.length;
            r.lat += dLat * Math.sin(a); r.lng += dLng * Math.cos(a);
            r.approx = true;
        });
    }
}

// 紙面に載る施設: 見つかった・遠すぎない・会員が「載せない」にしていない
const onSheet = r => r.lat != null && !r.tooFar && !r.excluded;

// 番号は紙面に載る施設だけに振る（見つからない・遠すぎる・載せない施設に番号を残すと①③⑨のように飛ぶ）
function renumber() {
    const walk = rows.filter(r => r.kind === 'walk' && onSheet(r)).sort((a, b) => a.minutes - b.minutes);
    const car = rows.filter(r => r.kind === 'car' && onSheet(r)).sort((a, b) => a.minutes - b.minutes);
    const rest = rows.filter(r => !onSheet(r));
    rows = [...walk, ...car, ...rest];
    rows.forEach((r, i) => { r.no = onSheet(r) ? i + 1 : ''; });
}

// 徒歩25分（2km）を超えたら、同じ名前の別の場所に当たった可能性が高い。紙面から外し、ドラッグで直せるようにする
function markTooFar(r) {
    r.tooFar = r.kind === 'walk' && r.lat != null && r.minutes > CONFIG.walkMaxMinutes;
}

// ---------- 編集用地図 ----------

async function drawEditMap() {
    $('editPanel').hidden = false;
    if (!editMap) {
        editMap = await ShuhenOsm.createMap('editMap', { center: property, zoom: 15 });
    }
    markers.forEach(m => m.remove());
    markers = [];
    const add = (lat, lng, el, onDrag, title) => {
        el.title = title;
        const m = new maplibregl.Marker({ element: el, draggable: true }).setLngLat([lng, lat]).addTo(editMap);
        m.on('dragend', () => { const ll = m.getLngLat(); onDrag({ lat: ll.lat, lng: ll.lng }); });
        markers.push(m);
    };
    add(property.lat, property.lng, ShuhenOsm.pinElement('★', '#c8553d', 30), async ll => { Object.assign(property, ll); await remeasureAll(); }, property.name);
    for (const r of rows) {
        if (r.lat == null) continue;
        add(r.lat, r.lng, ShuhenOsm.pinElement(r.excluded ? '×' : r.tooFar ? '?' : String(r.no), r.excluded || r.tooFar ? '#999' : r.kind === 'car' ? '#7a6a3a' : '#2f6f8f', 26),
            async ll => { Object.assign(r, ll); r.approx = false; r.coordSource = '地図で手直し'; await measure(r); renumber(); await drawEditMap(); drawRowTable(); },
            r.excluded ? `${r.name}（載せない）` : r.tooFar ? `${r.name}（遠すぎるため紙面から外しています。正しい場所へドラッグしてください）` : `${r.no}. ${r.name}`);
    }
    const station = rows.filter(r => r.kind === 'walk' && /駅/.test(r.type + r.name) && r.route && onSheet(r)).sort((a, b) => a.minutes - b.minutes)[0];
    ShuhenOsm.setRouteLine(editMap, 'stationRoute', station ? station.route.map(([lat, lng]) => ({ lat, lng })) : null);
    if (!drawEditMap.fitted) {
        const walk = rows.filter(r => r.kind === 'walk' && r.lat != null && !r.tooFar);
        const dists = walk.map(r => haversine(property, r)).sort((a, b) => a - b);
        const limit = Math.max(700, (dists[Math.floor(dists.length / 2)] || 0) * 2.2);
        ShuhenOsm.fitTo(editMap, [property, ...walk.filter(r => haversine(property, r) <= limit)], 50);
        drawEditMap.fitted = true;
    }
}

async function remeasureAll() {
    setStatus('徒歩分を計算し直しています…');
    for (const r of rows) if (r.lat != null) await measure(r);
    renumber();
    await drawEditMap();
    drawRowTable();
    setStatus('計算し直しました。');
}

function drawRowTable() {
    const btn = (r, i) => r.lat == null || r.tooFar ? '' : `<button type="button" class="toggleRow${r.excluded ? ' secondary' : ''}" data-i="${i}">${r.excluded ? '載せる' : '載せない'}</button>`;
    const where = r => {
        if (r.lat == null) return '<span class="warn">見つからず。右の「位置」に緯度,経度を入れると載せられます</span>';
        if (r.excluded) return '<span class="warn">載せない（紙面から外しています）</span>';
        return `測った値: ${r.kind === 'car' ? '車' : '徒歩'}${r.minutesApprox ? '約' : ''}${r.minutes}分（${Math.round(r.meters)}m）`
            + (r.tooFar ? '<span class="warn">（遠すぎます。別の場所に当たった可能性が高いので紙面から外しています。地図で灰色の？を正しい場所へドラッグしてください）</span>' : '')
            + (r.minutesApprox ? '<span class="warn">（概算）</span>' : '')
            + (r.approx ? '<span class="warn">（店名が地図データになく、目印から推定。だいたいの場所に出ています。違っていたら「載せない」でよい）</span>' : '')
            + (r.coordSource ? `<br><small>位置: ${esc(r.coordSource)}</small>` : '');
    };
    const shown = (r, i) => `<input type="text" class="dispMin" data-i="${i}" value="${esc(r.displayMinutes ?? '')}" placeholder="空＝測った値" style="width:7em">`
        + `<label style="display:inline;font-weight:400;font-size:12px"><input type="checkbox" class="noMin" data-i="${i}"${r.showMinutes === false ? ' checked' : ''}> 名前だけ</label>`;
    const pos = (r, i) => `<input type="text" class="manualPos" data-i="${i}" placeholder="35.05,136.96" value="${r.lat != null ? `${r.lat.toFixed(6)},${r.lng.toFixed(6)}` : ''}" style="width:12em">`;
    const tr = rows.map((r, i) => `<tr${r.excluded ? ' style="opacity:.55"' : ''}><td>${r.no}</td><td>${esc(r.name)}${r.unchecked ? '<br><span class="warn">AIが実在を確かめきれていません</span>' : ''}</td><td>${esc(r.type)}</td><td>${where(r)}</td><td>${shown(r, i)}</td><td>${pos(r, i)}</td><td>${btn(r, i)}</td><td>${esc(r.note)}</td></tr>`).join('');
    $('rowTable').innerHTML = `<tr><th>#</th><th>施設名</th><th>種類</th><th>所要</th><th>表示する分数</th><th>位置（緯度,経度）</th><th>紙面</th><th>吹き出し</th></tr>${tr}`;
    for (const b of $('rowTable').querySelectorAll('button.toggleRow')) b.addEventListener('click', () => toggleRow(rows[Number(b.dataset.i)]));
    for (const el of $('rowTable').querySelectorAll('input.dispMin')) el.addEventListener('change', () => { rows[Number(el.dataset.i)].displayMinutes = el.value.trim(); refreshSheet(); });
    for (const el of $('rowTable').querySelectorAll('input.noMin')) el.addEventListener('change', () => { rows[Number(el.dataset.i)].showMinutes = !el.checked; refreshSheet(); });
    for (const el of $('rowTable').querySelectorAll('input.manualPos')) el.addEventListener('change', () => setManualPos(rows[Number(el.dataset.i)], el.value));
}

// 地図データに無い施設は、緯度,経度を手で入れて載せる（OSM 本体は編集しない）
async function setManualPos(r, text) {
    const m = String(text).match(/(-?\d+(?:\.\d+)?)\s*[,、\s]\s*(-?\d+(?:\.\d+)?)/);
    if (!m) { setStatus('位置は「35.0538,136.9589」のように 緯度,経度 で入れてください。'); return; }
    r.lat = Number(m[1]); r.lng = Number(m[2]); r.approx = false; r.coordSource = '手入力';
    await measure(r);
    renumber();
    drawEditMap.fitted = false; // 手で足した施設も入るように範囲を合わせ直す
    await drawEditMap();
    drawRowTable();
    setStatus(`${r.name} の位置を手で入れました。`);
}

async function refreshSheet() {
    if (!$('sheetHost').hidden) await buildSheet();
}

// 貼った表を書き換えずに、施設を紙面から外す／戻す（番号を詰め直し、A4 ができていれば作り直す）
async function toggleRow(r) {
    r.excluded = !r.excluded;
    renumber();
    await drawEditMap();
    drawRowTable();
    setStatus(`${r.name} を${r.excluded ? '紙面から外しました' : '紙面に戻しました'}。`);
    if (!$('sheetHost').hidden) await buildSheet();
}

// ---------- 実行 ----------

async function run() {
    $('btnRun').disabled = true;
    try {
        const name = $('propName').value.trim();
        const addr = $('propAddr').value.trim();
        if (!name || !addr) throw new Error('物件名と住所を入れてください。');
        const parsed = parseTable($('tableIn').value);
        bubbles = parsed.bubbles;
        setStatus('物件の位置を探しています…');
        propertyAddr = addr;
        const p = await locateProperty(addr);
        if (!p) throw new Error('物件の住所が見つかりませんでした。町名までに短くして試してください。');
        property = { name, lat: p.lat, lng: p.lng };
        rows = parsed.facilities.map(f => ({ ...f, lat: null, lng: null }));
        let i = 0;
        for (const r of rows) {
            i += 1;
            setStatus(`施設の位置を探しています（${i}/${rows.length}）… ${r.name}`);
            const hit = await locateFacility(r);
            if (hit) { r.lat = hit.lat; r.lng = hit.lng; r.approx = hit.approx; await measure(r); }
        }
        spreadDuplicates();
        renumber();
        drawEditMap.fitted = false;
        await drawEditMap();
        drawRowTable();
        const miss = rows.filter(r => r.lat == null).length;
        const far = rows.filter(r => r.tooFar).length;
        const approx = rows.filter(r => r.approx).length;
        setStatus(`ピンを立てました（${rows.length - miss - far}/${rows.length}件）。` + (p.approx ? '\n物件の位置は住所の一部から推定しています。★をドラッグして合わせてください。' : '') + (approx ? `\n${approx}件は目印から推定した位置です。` : '') + (miss ? `\n${miss}件は見つかりませんでした。住所・目印を足すか、紙面から外してください。` : '') + (far ? `\n${far}件は徒歩${CONFIG.walkMaxMinutes}分より遠く、別の場所に当たった可能性があるため紙面から外しました（地図の灰色の？）。` : '') + (miss || approx ? '\n推定の店は、だいたいの場所に出ています。違っていたり載せたくない店は、下の一覧の「載せない」を押してください。' : ''));
    } catch (e) {
        setStatus(e.message);
    } finally {
        $('btnRun').disabled = false;
    }
}

// ---------- A4 叩き台（地図は実タイルを合成した画像） ----------

// 地図の土台は、編集用地図の今の表示（OpenFreeMap・文字なし）をそのまま画像にする。出典は右下に入る
async function renderMapImage() {
    const snap = await ShuhenOsm.snapshotBase(editMap);
    const canvas = snap.canvas;
    const W = canvas.width, H = canvas.height;
    const ctx = canvas.getContext('2d');
    const u = W / 760; // 紙面での見た目をそろえる基準
    const xy = (lat, lng) => snap.project(lat, lng);
    lastSnap = snap;

    // 最寄り駅（徒歩・種類に「駅」）→物件の動線
    const station = rows.filter(r => r.kind === 'walk' && /駅/.test(r.type + r.name) && r.route && onSheet(r)).sort((a, b) => a.minutes - b.minutes)[0];
    if (station) {
        ctx.save();
        ctx.strokeStyle = '#c8553d'; ctx.lineWidth = 3.5 * u; ctx.setLineDash([8 * u, 6 * u]); ctx.lineCap = 'round';
        ctx.beginPath();
        station.route.forEach(([lat, lng], i) => { const [x, y] = xy(lat, lng); i ? ctx.lineTo(x, y) : ctx.moveTo(x, y); });
        ctx.stroke();
        ctx.restore();
    }
    const dot = (x, y, r, fill, label, font) => {
        ctx.beginPath(); ctx.arc(x, y, r, 0, Math.PI * 2);
        ctx.fillStyle = fill; ctx.fill();
        ctx.lineWidth = 2.5 * u; ctx.strokeStyle = '#fff'; ctx.stroke();
        ctx.fillStyle = '#fff'; ctx.font = font; ctx.textAlign = 'center'; ctx.textBaseline = 'middle';
        ctx.fillText(label, x, y + 1);
    };
    const [px, py] = xy(property.lat, property.lng);
    dot(px, py, 17 * u, '#c8553d', '★', `700 ${17 * u}px sans-serif`);
    // 地図画像に文字（物件名・施設名・分数）は焼き込まない。名前は紙面の見出し・一覧と「文字編集用SVG」の文字の層
    const tw = 0;
    // 施設ピンは物件ラベルより手前に描く。近すぎるピンは描く位置だけ押し離す
    const R = 13 * u;
    const pins = [];
    for (const r of rows) {
        if (!onSheet(r)) continue;
        const [x, y] = xy(r.lat, r.lng);
        r.offMap = x < R || y < R || x > W - R || y > H - R;
        if (!r.offMap) pins.push({ r, x, y });
    }
    for (let k = 0; k < 30; k++) {
        let moved = false;
        for (let i = 0; i < pins.length; i++) {
            for (let j = i + 1; j < pins.length; j++) {
                const a = pins[i], b = pins[j];
                const dx = b.x - a.x, dy = b.y - a.y, d = Math.hypot(dx, dy) || 0.01, need = R * 2.15;
                if (d >= need) continue;
                const push = (need - d) / 2, ux = d > 0.01 ? dx / d : 1, uy = d > 0.01 ? dy / d : 0;
                a.x -= ux * push; a.y -= uy * push; b.x += ux * push; b.y += uy * push;
                moved = true;
            }
        }
        // 物件の★と物件名ラベルの上にも重ねない
        const lx0 = px - tw / 2 - 6 * u - R, lx1 = px + tw / 2 + 6 * u + R, ly0 = py + 21 * u - R, ly1 = py + 43 * u + R;
        for (const p of pins) {
            const dx = p.x - px, dy = p.y - py, d = Math.hypot(dx, dy) || 0.01, need = 17 * u + R + 2 * u;
            if (d < need) { p.x = px + dx / d * need; p.y = py + dy / d * need; moved = true; }
            if (p.x > lx0 && p.x < lx1 && p.y > ly0 && p.y < ly1) {
                if (p.y - ly0 < ly1 - p.y) p.y = ly0; else p.y = ly1;
                moved = true;
            }
        }
        if (!moved) break;
    }
    for (const { r, x, y } of pins) dot(x, y, R, r.kind === 'car' ? '#7a6a3a' : '#2f6f8f', String(r.no), `700 ${14 * u}px sans-serif`);
    return canvas.toDataURL('image/png');
}

function sheetHtml(imgSrc) {
    const li = r => `<li class="${r.kind}"><span class="no">${r.no}</span><span class="name">${esc(r.name)}</span><span class="min">${esc(minuteText(r))}${r.offMap ? '（地図外）' : ''}</span>${r.note ? `<span class="note">${esc(r.note)}</span>` : ''}</li>`;
    const walk = rows.filter(r => r.kind === 'walk' && onSheet(r));
    const car = rows.filter(r => r.kind === 'car' && onSheet(r));
    const approx = rows.some(r => r.minutesApprox && onSheet(r));
    const dense = walk.length + car.length > 6 ? ' dense' : '';
    return `<div class="sheet${dense}">
<h2>${esc(property.name)} 周辺MAP</h2>
${$('areaCopy').value.trim() ? `<p class="area">${esc($('areaCopy').value.trim())}</p>` : ''}
<img class="mapimg" src="${imgSrc}" alt="${esc(property.name)}の周辺地図">
<div class="lists${car.length ? '' : ' single'}">
<div><h3>歩いて行ける</h3><ol>${walk.map(li).join('')}</ol></div>
${car.length ? `<div><h3>車で行ける</h3><ol>${car.map(li).join('')}</ol></div>` : ''}
</div>
${bubbles.length ? `<div class="bubbles">${bubbles.slice(0, 2).map(b => `<div class="bubble">${esc(b)}</div>`).join('')}</div>` : ''}
<p class="credit">徒歩分は道のり80m＝1分（端数切り上げ）。表示の分数は作成者が確かめた値です。${approx ? '一部は直線距離からの概算です。' : ''}掲載情報は作成時点のものです。<br>${esc(CONFIG.credit)}</p>
</div>`;
}

async function buildSheet() {
    $('btnSheet').disabled = true;
    setStatus('叩き台を作っています…');
    try {
        sheetDataUrl = await renderMapImage();
        $('sheetHost').innerHTML = sheetHtml(sheetDataUrl);
        $('sheetHost').hidden = false;
        $('btnPrint').disabled = false;
        $('btnHtml').disabled = false;
        $('btnSvg').disabled = false;
        $('finishPanel').hidden = false;
        $('sheetHost').scrollIntoView({ behavior: 'smooth' });
        setStatus('叩き台ができました。下に表示しています。');
    } catch (e) {
        setStatus(`叩き台を作れませんでした: ${e.message}`);
    } finally {
        $('btnSheet').disabled = false;
    }
}

function saveHtml() {
    const own = [...document.styleSheets].find(s => s.ownerNode && s.ownerNode.tagName === 'STYLE');
    const css = [...own.cssRules].map(r => r.cssText).filter(t => /^(:root|\.sheet|\*|body|@media print|@page)/.test(t)).join('\n');
    const doc = `<!DOCTYPE html><html lang="ja"><head><meta charset="UTF-8"><title>${esc(property.name)} 周辺MAP 叩き台</title>
<!-- AI仕上げ用: 地図画像・施設名・徒歩分・出典は変えず、見た目（配色・フォント・余白・吹き出しの形）だけを整えてください。地図画像は src="map.png" のままにしてください（叩き台ページが差し込みます）。 -->
<style>${css}</style></head><body>${sheetHtml(MAP_PLACEHOLDER)}</body></html>`;
    const a = document.createElement('a');
    a.href = URL.createObjectURL(new Blob([doc], { type: 'text/html' }));
    const d = new Date(), z = n => String(n).padStart(2, '0');
    a.download = `${property.name}_周辺MAP_叩き台_${d.getFullYear()}${z(d.getMonth() + 1)}${z(d.getDate())}_${z(d.getHours())}${z(d.getMinutes())}.html`;
    a.click();
}

// ---------- AIの仕上げHTMLを取り込む ----------
// 地図画像は数MBあり、チャットAIに渡すと返せない（途中で切れる）ので、仕上げ用HTMLでは
// map.png という仮の名前にしておき、戻ってきたHTMLにここで差し込む。
const MAP_PLACEHOLDER = 'map.png';

function finishCheck(html) {
    const text = html.replace(/<[^>]+>/g, ' ').replace(/\s+/g, '');
    const plain = s => s.replace(/\s+/g, '');
    const lost = [];
    for (const r of rows.filter(onSheet)) {
        const min = plain(minuteText(r));
        if (!text.includes(plain(r.name))) lost.push(`${r.no}. ${r.name} の名前`);
        else if (min && !text.includes(min)) lost.push(`${r.no}. ${r.name} の「${min}」`);
    }
    if (!text.includes('OpenStreetMap')) lost.push('出典表記（© OpenStreetMap contributors）');
    if (!html.includes(MAP_PLACEHOLDER)) lost.push('地図画像（src="map.png"）');
    return lost;
}

function previewFinish() {
    let html = $('finishIn').value.trim().replace(/^```[a-z]*\s*/i, '').replace(/```\s*$/, '');
    const start = html.search(/<!DOCTYPE|<html/i);
    if (start < 0) { $('finishCheck').textContent = 'HTMLが見つかりません。<!DOCTYPE html> から </html> まで貼ってください。'; return; }
    html = html.slice(start);
    const lost = finishCheck(html);
    $('finishCheck').innerHTML = lost.length
        ? `<span class="warn">元の叩き台と違うところがあります。チャットに「情報は変えないで」と伝えて出し直してもらってください。\n・${lost.map(esc).join('\n・')}</span>`
        : '施設名・徒歩分・出典は元の叩き台と同じです。';
    const frame = $('finishFrame');
    frame.srcdoc = html.split(`"${MAP_PLACEHOLDER}"`).join(`"${sheetDataUrl}"`).split(`'${MAP_PLACEHOLDER}'`).join(`'${sheetDataUrl}'`);
    frame.style.display = 'block';
    $('btnFinishPrint').disabled = false;
}

$('btnRun').addEventListener('click', run);
$('btnFinish').addEventListener('click', previewFinish);
$('btnFinishPrint').addEventListener('click', () => $('finishFrame').contentWindow.print());
$('btnSample').addEventListener('click', () => {
    $('propName').value = SAMPLE.name;
    $('propAddr').value = SAMPLE.addr;
    $('areaCopy').value = SAMPLE.area;
    $('tableIn').value = SAMPLE.table;
});
$('btnSheet').addEventListener('click', buildSheet);

// 初級モード（初期表示）と中級の機能の切り替え。選んだ表示はこの端末に覚えておく
function setBeginner(on) {
    document.body.classList.toggle('beginner', on);
    $('modeLabel').textContent = on ? 'いまは「初級」の画面です。' : 'いまは中級の機能も表示しています。';
    $('btnMode').textContent = on ? '中級の機能を表示' : '初級の画面に戻す';
    try { localStorage.setItem('shuhenOsmMode', on ? 'beginner' : 'advanced'); } catch (e) { /* 保存できない環境では毎回初級 */ }
}
$('btnMode').addEventListener('click', () => setBeginner(!document.body.classList.contains('beginner')));
let savedMode = null;
try { savedMode = localStorage.getItem('shuhenOsmMode'); } catch (e) { /* noop */ }
setBeginner(savedMode !== 'advanced');
$('btnPrint').addEventListener('click', () => window.print());
$('btnHtml').addEventListener('click', saveHtml);

// 文字を直せる地図（SVG）: 土台は画像、ピン番号・施設名・分数・出典は文字の層
$('btnSvg').addEventListener('click', () => {
    if (!lastSnap) return;
    const pins = [{ no: '★', lat: property.lat, lng: property.lng, color: '#c8553d', label: property.name, sub: '' }]
        .concat(rows.filter(onSheet).map(r => ({ no: String(r.no), lat: r.lat, lng: r.lng, color: r.kind === 'car' ? '#7a6a3a' : '#2f6f8f', label: r.name, sub: minuteText(r) })));
    const svg = ShuhenOsm.buildEditableSvg(lastSnap, pins);
    ShuhenOsm.download(`${property.name}_周辺MAP_文字編集用.svg`, new Blob([svg], { type: 'image/svg+xml' }));
});
