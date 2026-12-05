// 周辺MAP 番号ピン（project-GE 別ページ。管理会社検索 app.js とは独立）
// 2026-12-03: Google マップ（Maps JS・Geocoding・Places・Directions）をやめ、OpenStreetMap 版に置き換えた。
//   地図の土台 = OpenFreeMap（OSM ベクトル・商用可・キー不要）を文字なしで表示、住所 = 国土地理院→Nominatim、
//   施設 = Nominatim、徒歩動線 = FOSSGIS 経路計算（1秒1件）。共通部品は shuhen-osm-core.js。APIキーは不要。

let map;
let markers = [];
let lastCoords = [];
let lastRoute = null;
let mapOnly = false;
let lastPropertyCenter = null;

document.addEventListener('DOMContentLoaded', () => {
    const cleanToggle = document.getElementById('cleanStyleToggle');
    const hidePinsToggle = document.getElementById('hidePinsToggle');
    const routeToggle = document.getElementById('walkRouteToggle');
    const splitBtn = document.getElementById('bulkSplitButton');
    if (splitBtn) {
        splitBtn.addEventListener('click', () => {
            applyBulkPasteToFields();
        });
    }
    if (cleanToggle) {
        const savedClean = localStorage.getItem('shuhenCleanStyle');
        if (savedClean !== null) cleanToggle.checked = savedClean === '1';
        cleanToggle.addEventListener('change', () => {
            localStorage.setItem('shuhenCleanStyle', cleanToggle.checked ? '1' : '0');
            applyMapDisplayOptions();
        });
    }
    if (hidePinsToggle) {
        hidePinsToggle.addEventListener('change', () => applyMapDisplayOptions());
    }
    if (routeToggle) {
        const savedRoute = localStorage.getItem('shuhenWalkRoute');
        if (savedRoute !== null) routeToggle.checked = savedRoute === '1';
        routeToggle.addEventListener('change', () => {
            localStorage.setItem('shuhenWalkRoute', routeToggle.checked ? '1' : '0');
            if (lastCoords.length && map) {
                updateWalkRoute(lastCoords).catch((err) => console.error(err));
            }
        });
    }
});

function isCleanStyleOn() {
    const el = document.getElementById('cleanStyleToggle');
    return el ? el.checked : true;
}

function isHidePinsOn() {
    const el = document.getElementById('hidePinsToggle');
    return el ? el.checked : false;
}

function isWalkRouteOn() {
    const el = document.getElementById('walkRouteToggle');
    return el ? el.checked : false;
}

function applyMapDisplayOptions() {
    if (!map) return;
    // 土台はいつも文字なし（OSM）。「ピンを隠す」だけ反映する
    const hide = isHidePinsOn();
    markers.forEach((m) => { m.getElement().style.display = hide ? 'none' : ''; });
}

/** 全角縦棒などを半角 | に揃える（Step1.2／デモコピペの揺れ対策） */
function normalizePipes(text) {
    return String(text || '')
        .replace(/\uFF5C/g, '|') // ｜ FULLWIDTH VERTICAL LINE
        .replace(/\u2502/g, '|') // │ BOX DRAWINGS
        .replace(/\u2503/g, '|');
}

function looksLikeAddressLine(line) {
    const t = String(line || '').trim();
    if (!t || t.includes('|')) return false;
    return /[都道府県]/.test(t) || /市|区|町|村/.test(t) || /^〒/.test(t);
}

function looksLikePlaceLine(line) {
    const t = normalizePipes(line).trim();
    if (!t) return false;
    if (/^#{1,6}\s/.test(t)) return false;
    if (/^=====/.test(t) || /^-----/.test(t)) return false;
    if (/^(使い方|アプリ:|補足|Access参考|※)/i.test(t)) return false;
    if (/物件住所|物件ラベル|施設リスト|店・施設リスト|Step1\.2|コピペ/.test(t)) return false;
    if (/^（/.test(t) && t.includes('）')) return false;
    const parts = t.split('|').map((s) => s.trim()).filter(Boolean);
    if (parts.length >= 2) return true;
    // P1 だけの行は施設行とみなさない
    return false;
}

function extractFencedBlocks(text) {
    const blocks = [];
    const re = /```[^\n]*\n?([\s\S]*?)```/g;
    let m;
    while ((m = re.exec(text))) {
        const body = (m[1] || '').trim();
        if (body) blocks.push(body);
    }
    return blocks;
}

/**
 * Step1.2 の ## E 全文／デモ txt／3欄バラバラ、いずれでも住所・ラベル・施設行に分解する。
 * @returns {{ address: string, label: string, placesText: string, placeCount: number, warnings: string[] }}
 */
function parseBulkStep2Input(raw) {
    const text = normalizePipes(raw).trim();
    const warnings = [];
    let address = '';
    let label = '';
    let placeLines = [];

    if (!text) {
        return { address, label, placesText: '', placeCount: 0, warnings };
    }

    // デモ／手順用: ===== 物件住所 ===== 形式
    const addrSec = text.match(/=====\s*物件住所\s*=====\s*\r?\n([^\r\n=]+)/);
    const labelSec = text.match(/=====\s*物件ラベル[^\n=]*=====\s*\r?\n([^\r\n=]+)/);
    const listSec = text.match(
        /=====\s*(?:店・)?施設リスト[^\n=]*=====\s*\r?\n([\s\S]*?)(?=\r?\n=====|\r?\n-----|\r?\nAccess|$)/i
    );
    if (addrSec) address = addrSec[1].trim();
    if (labelSec) label = labelSec[1].trim();
    if (listSec) {
        placeLines = listSec[1]
            .split(/\r?\n/)
            .map((l) => l.trim())
            .filter(looksLikePlaceLine);
    }

    // Markdown の ``` コードブロック（## E の E-1/E-2/E-3）
    const blocks = extractFencedBlocks(text);
    if (blocks.length) {
        const singleLines = [];
        const multiPlace = [];
        for (const b of blocks) {
            const lines = b
                .split(/\r?\n/)
                .map((l) => l.trim())
                .filter(Boolean);
            if (lines.length === 1 && !lines[0].includes('|')) {
                singleLines.push(lines[0]);
            } else if (lines.some((l) => looksLikePlaceLine(l))) {
                multiPlace.push(...lines.filter(looksLikePlaceLine));
            }
        }
        if (!address) {
            const a = singleLines.find(looksLikeAddressLine);
            if (a) address = a;
        }
        if (!label) {
            const rest = singleLines.filter((l) => l !== address);
            if (rest.length) label = rest[0];
        }
        if (!placeLines.length && multiPlace.length) placeLines = multiPlace;
    }

    // 見出し付きプレーン（### E-1. 物件住所 の次行、など）
    if (!address) {
        const m = text.match(/(?:E-1[^\n]*物件住所|物件住所)[^\n]*\r?\n+([^\r\n`#=]+)/i);
        if (m && looksLikeAddressLine(m[1])) address = m[1].trim();
    }
    if (!label) {
        const m = text.match(/(?:E-2[^\n]*物件ラベル|物件ラベル\s*\(?P0\)?)[^\n]*\r?\n+([^\r\n`#=|]+)/i);
        if (m) label = m[1].trim();
    }

    // フォールバック: 全文から施設行／住所行を拾う
    if (!placeLines.length) {
        placeLines = text
            .split(/\r?\n/)
            .map((l) => l.trim())
            .filter(looksLikePlaceLine);
    }
    if (!address) {
        const a = text
            .split(/\r?\n/)
            .map((l) => l.trim().replace(/^住所[:：]\s*/, ''))
            .find(looksLikeAddressLine);
        if (a) address = a;
    }
    if (!label) {
        const m = text.match(/(?:物件名|ラベル)[:：]\s*([^\r\n|]+)/);
        if (m) label = m[1].trim();
    }

    // ゴミ行が施設に紛れたときの警告
    const junkish = placeLines.filter((l) => l.split('|').length < 2);
    if (junkish.length) {
        warnings.push('施設行に縦棒（|）が無い行があります。未ヒットになりやすいです。');
    }
    if (placeLines.length === 0) {
        warnings.push('施設リスト行（例: P1 | 検索クエリ | 表示名）が見つかりません。');
    }
    if (!address) {
        warnings.push('物件住所が見つかりません。');
    }

    return {
        address,
        label,
        placesText: placeLines.join('\n'),
        placeCount: placeLines.length,
        warnings,
    };
}

/** 一括欄の内容を3欄へ振り分け。成功時 true */
function applyBulkPasteToFields() {
    const bulkEl = document.getElementById('bulkStep2Paste');
    const raw = (bulkEl && bulkEl.value.trim()) || '';
    // 一括が空なら、施設リスト欄に ## E 全文が入っているケースを救済
    const placesEl = document.getElementById('placesList');
    const source =
        raw ||
        (placesEl &&
        (placesEl.value.includes('=====') ||
            placesEl.value.includes('```') ||
            placesEl.value.includes('## E') ||
            placesEl.value.includes('物件住所'))
            ? placesEl.value
            : '');
    if (!source.trim()) {
        showError('「## E 一括貼付」欄に Step1.2 の ## E 全文（またはデモ用 txt）を貼ってから「振り分け」を押してください。');
        return false;
    }
    const parsed = parseBulkStep2Input(source);
    const addrEl = document.getElementById('propertyAddress');
    const labelEl = document.getElementById('propertyLabel');
    if (parsed.address && addrEl) addrEl.value = parsed.address;
    if (parsed.label && labelEl) labelEl.value = parsed.label;
    if (parsed.placesText && placesEl) placesEl.value = parsed.placesText;
    if (bulkEl && raw) {
        // 振り分け後も一括欄は残す（再実行用）
    }
    if (!parsed.address || parsed.placeCount === 0) {
        showError(
            '振り分けに失敗しました。' +
                (parsed.warnings.length ? parsed.warnings.join(' ') : '') +
                ' E-1住所・E-2物件名・E-3の「P1 | クエリ | 表示名」形式を確認してください。'
        );
        return false;
    }
    hideError();
    const tip = document.getElementById('bulkPasteStatus');
    if (tip) {
        tip.textContent = `振り分け完了: 住所あり / ラベル「${parsed.label || '（空）'}」 / 施設 ${parsed.placeCount} 行` +
            (parsed.warnings.length ? ` ※${parsed.warnings[0]}` : '');
    }
    return true;
}

function parsePlacesList(text) {
    return normalizePipes(text)
        .split(/\r?\n/)
        .map((line) => line.trim())
        .filter((line) => looksLikePlaceLine(line))
        .map((line) => {
            const parts = line.split('|').map((s) => s.trim()).filter(Boolean);
            if (parts.length >= 3) {
                return { id: parts[0], query: parts[1], name: parts[2] };
            }
            if (parts.length === 2) {
                return { id: parts[0], query: parts[1], name: parts[1] };
            }
            return { id: '?', query: parts[0], name: parts[0] };
        });
}

function showError(message) {
    const errorDiv = document.getElementById('errorMessage');
    errorDiv.textContent = message;
    errorDiv.style.display = 'block';
    document.getElementById('resultsSection').style.display = 'none';
    resetPinButton();
}

function hideError() {
    document.getElementById('errorMessage').style.display = 'none';
}

function setPinButtonLoading(loading) {
    const button = document.getElementById('pinButton');
    const buttonText = button.querySelector('.button-text');
    const spinner = button.querySelector('.loading-spinner');
    button.disabled = loading;
    buttonText.style.display = loading ? 'none' : 'inline';
    spinner.style.display = loading ? 'inline' : 'none';
}

function resetPinButton() {
    setPinButtonLoading(false);
}

function clearMarkers() {
    markers.forEach((m) => m.remove());
    markers = [];
}

function clearRouteOverlay() {
    if (map) ShuhenOsm.setRouteLine(map, 'walkRoute', null);
    lastRoute = null;
    const el = document.getElementById('routeSummary');
    if (el) el.textContent = '';
}

async function geocodeAddress(address) {
    const hit = await ShuhenOsm.geocodeAddress(address);
    if (!hit) return { ok: false, status: 'ZERO_RESULTS' };
    return { lat: hit.lat, lng: hit.lng, formatted: hit.label || address, status: 'OK', source: hit.source };
}

async function findPlace(query, near) {
    const tries = [query];
    const plain = String(query || '').replace(/^.*?線\s*/, '').replace(/駅$/, '');
    if (plain && plain !== query) tries.push(plain);
    for (const q of tries) {
        const hit = await ShuhenOsm.findPlace(q, near, 3);
        if (hit) return { ok: true, name: hit.label.split(',')[0], lat: hit.lat, lng: hit.lng, formatted: hit.label, status: 'OK' };
    }
    return { ok: false, status: 'ZERO_RESULTS' };
}

function looksLikeStation(row) {
    if (!row || row.isProperty) return false;
    const blob = `${row.id || ''} ${row.name || ''} ${row.query || ''} ${row.resolvedName || ''}`;
    return /駅/.test(blob);
}

async function updateWalkRoute(rows) {
    clearRouteOverlay();
    const summary = document.getElementById('routeSummary');
    if (!isWalkRouteOn()) {
        if (summary) summary.textContent = '徒歩動線: OFF';
        return;
    }
    if (!map) return;
    const property = rows.find((r) => r.isProperty && r.ok && r.lat != null);
    const stations = rows.filter((r) => r.ok && r.lat != null && looksLikeStation(r));
    if (!property) {
        if (summary) summary.textContent = '徒歩動線: 物件ピンがありません';
        return;
    }
    if (!stations.length) {
        if (summary) summary.textContent = '徒歩動線: 駅候補がリストにありません（名称に「駅」を含めてください）';
        return;
    }
    let best = null;
    for (const st of stations) {
        const r = await ShuhenOsm.route({ lat: st.lat, lng: st.lng }, { lat: property.lat, lng: property.lng }, 'walk');
        if (!r || r.approx || !r.path) continue;
        if (!best || r.meters < best.meters) best = { station: st, ...r };
    }
    if (!best) {
        if (summary) summary.textContent = '徒歩動線: 経路を取得できませんでした（少し待ってもう一度）';
        return;
    }
    ShuhenOsm.setRouteLine(map, 'walkRoute', best.path, '#c0392b');
    lastRoute = {
        mode: 'WALKING',
        fromStationId: best.station.id,
        fromStationName: best.station.name,
        toPropertyId: 'P0',
        meters: Math.round(best.meters),
        minutes: best.minutes,
        rule: '道のり80m=1分（切り上げ）・OSM（FOSSGIS 経路計算）',
        path: best.path,
    };
    if (summary) {
        summary.textContent = `徒歩動線: ${best.station.id} ${best.station.name} → 物件（徒歩${best.minutes}分 / ${Math.round(best.meters)}m・測った値）`;
    }
}

async function runNumberedPins() {
    let address = document.getElementById('propertyAddress').value.trim();
    let places = parsePlacesList(document.getElementById('placesList').value);
    const bulkRaw = (document.getElementById('bulkStep2Paste') || {}).value || '';

    // 住所が空／施設0件／一括欄あり → 自動振り分け（## E 全文の手分け忘れ対策）
    const placesRaw = document.getElementById('placesList').value;
    const needBulk =
        Boolean(bulkRaw.trim()) ||
        (!address && placesRaw.trim()) ||
        (places.length === 0 && placesRaw.trim());
    if (needBulk) {
        const ok = applyBulkPasteToFields();
        if (!ok && !document.getElementById('propertyAddress').value.trim()) return;
        address = document.getElementById('propertyAddress').value.trim();
        places = parsePlacesList(document.getElementById('placesList').value);
    }

    const propertyLabel = document.getElementById('propertyLabel').value.trim() || '物件';
    if (!address) {
        showError(
            '物件住所が空です。「## E 一括貼付」に Step1.2 の ## E 全文を貼るか、物件住所欄へ E-1 を入れてください。'
        );
        return;
    }
    if (places.length === 0) {
        showError(
            '施設リストが空、または形式が不正です。1行を「P1 | 検索クエリ | 表示名」（半角|）にしてください。全角｜や見出しだけの貼付は失敗します。'
        );
        return;
    }
    const weak = places.filter((p) => p.id === '?' || !p.query);
    if (weak.length >= Math.max(2, Math.ceil(places.length / 2))) {
        showError(
            `施設行の形式が崩れている可能性が高いです（${weak.length}/${places.length} 行）。## E の E-3 だけ、または「振り分け」後のリストを確認してください。`
        );
        return;
    }

    hideError();
    setPinButtonLoading(true);
    try {
        const geo = await geocodeAddress(address);
        if (!geo || geo.lat == null) {
            showError('物件住所の位置が見つかりませんでした。町名までに短くして試してください。');
            return;
        }
        const property = geo;
        const rows = [
            { id: 'P0', query: address, name: propertyLabel, lat: property.lat, lng: property.lng, formatted: property.formatted, ok: true, isProperty: true },
        ];
        // 施設検索は 1秒1件（Nominatim の利用ルール）なので件数ぶん時間がかかる
        let n = 0;
        for (const p of places) {
            n += 1;
            const tip = document.getElementById('resultsCount');
            if (tip) tip.textContent = `施設の位置を探しています（${n}/${places.length}）…`;
            const found = await findPlace(p.query, property);
            rows.push({
                id: p.id,
                query: p.query,
                name: p.name,
                lat: found.ok ? found.lat : null,
                lng: found.ok ? found.lng : null,
                formatted: found.ok ? found.formatted : '',
                resolvedName: found.ok ? found.name : '',
                ok: found.ok,
                status: found.status || '',
                isProperty: false,
            });
        }
        lastCoords = rows;
        lastPropertyCenter = property;
        await renderMapAndList(property, rows);
        await updateWalkRoute(rows);
        document.getElementById('mapOnlyButton').disabled = false;
        document.getElementById('copyJsonButton').disabled = false;
        const applyBtn = document.getElementById('applyStyleButton');
        if (applyBtn) applyBtn.disabled = false;
        resetPinButton();
    } catch (err) {
        console.error(err);
        showError(`エラー: ${err.message || err}`);
    }
}

async function renderMapAndList(property, rows) {
    clearMarkers();
    if (!map) {
        map = await ShuhenOsm.createMap('map', { center: property, zoom: 15 });
    }
    clearRouteOverlay();
    const okRows = rows.filter((r) => r.ok && r.lat != null);
    const hide = isHidePinsOn();
    okRows.forEach((r) => {
        const el = ShuhenOsm.pinElement(r.isProperty ? '★' : String(r.id).replace(/^P/, ''), r.isProperty ? '#c0392b' : '#2980b9', r.isProperty ? 30 : 26);
        el.title = `${r.id} ${r.name}`;
        if (hide) el.style.display = 'none';
        const m = new maplibregl.Marker({ element: el, draggable: true }).setLngLat([r.lng, r.lat]).addTo(map);
        // ずれていたらドラッグで直せる（OSM 本体は編集しない。この画面の座標だけ変わる）
        m.on('dragend', () => {
            const ll = m.getLngLat();
            r.lat = ll.lat; r.lng = ll.lng; r.coordSource = '地図で手直し';
            updateWalkRoute(lastCoords).catch((err) => console.error(err));
        });
        markers.push(m);
    });
    ShuhenOsm.fitTo(map, okRows, 64);

    const failCount = rows.filter((r) => !r.ok).length;
    document.getElementById('resultsSection').style.display = 'block';
    setTimeout(() => map.resize(), 50);
    document.getElementById('resultsTitle').textContent = `${property.formatted || '物件'} 周辺`;
    let countMsg = `成功 ${okRows.length} 件` + (failCount ? ` / 失敗 ${failCount} 件` : '');
    countMsg += '　※地図は OpenStreetMap（文字なし）。ずれたピンはドラッグで直せます';
    if (isHidePinsOn()) countMsg += '　※「ピンを隠す」ON中';
    document.getElementById('resultsCount').textContent = countMsg;

    const esc = (t) => String(t ?? '').replace(/[&<>"]/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c]));
    const list = document.getElementById('pinList');
    list.innerHTML = rows
        .map((r) => {
            if (r.ok) {
                return `<div class="result-card">
                    <h3>${esc(r.id)} — ${esc(r.name)}</h3>
                    <p>${r.resolvedName && r.resolvedName !== r.name ? `OSM名: ${esc(r.resolvedName)}<br>` : ''}
                    ${esc(r.formatted)}<br>
                    <small>${r.lat.toFixed(6)}, ${r.lng.toFixed(6)}</small></p>
                </div>`;
            }
            return `<div class="result-card result-card-fail">
                <h3>${esc(r.id)} — ${esc(r.name)}（未ヒット）</h3>
                <p>検索語: ${esc(r.query)}<br><small>OpenStreetMap に無い店は見つかりません。座標が分かれば JSON に足してください</small></p>
            </div>`;
        })
        .join('');
}

function toggleMapOnly() {
    mapOnly = !mapOnly;
    document.body.classList.toggle('map-only-mode', mapOnly);
    document.getElementById('mapOnlyBar').style.display = mapOnly ? 'flex' : 'none';
    const btn = document.getElementById('mapOnlyButton');
    if (btn) btn.textContent = mapOnly ? '通常表示に戻す' : 'マップのみ表示';
    if (map) setTimeout(() => map.resize(), 100);
}

function copyCoordsJson() {
    if (!lastCoords.length) return;
    const payload = {
        generatedAt: new Date().toISOString(),
        property: lastCoords.find((r) => r.id === 'P0') || null,
        pins: lastCoords,
        walkRoute: lastRoute,
    };
    navigator.clipboard.writeText(JSON.stringify(payload, null, 2)).then(
        () => {
            const btn = document.getElementById('copyJsonButton');
            const prev = btn.textContent;
            btn.textContent = 'コピーしました';
            setTimeout(() => {
                btn.textContent = prev;
            }, 1500);
        },
        () => showError('クリップボードへのコピーに失敗しました。')
    );
}
