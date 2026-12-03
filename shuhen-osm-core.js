// 周辺MAP 共通部品（ブラウザ版・Google マップ不使用）— 2026-12-03
// shuhen-osm.html / shuhen-map.html / shuhen-auto.html から読み込む。
//
// 地図の土台: OpenFreeMap（OpenStreetMap のベクトルデータ。商用可・キー不要）を MapLibre GL で描く。
//            文字の層（symbol）は全部外し、道路・線路・川・公園・建物だけにする。施設名・分数は画面の別の層。
//            公式タイル tile.openstreetmap.org・Overpass 本家は使わない。
// 住所 → 位置: 国土地理院の住所検索 → 見つからない時だけ Nominatim（1秒1件・結果は保存して同じ問い合わせをしない）
// 施設 → 位置: Nominatim（1秒1件・物件のまわりに限定）
// 徒歩の道のり: FOSSGIS の経路計算（routing.openstreetmap.de、1秒1件・少量）。分数は道のり 80m=1分、切り上げ
// 出典: 地図の右下に「© OpenStreetMap contributors」（MapLibre の表示に加え、書き出し画像にも入れる）
(function (global) {
    'use strict';

    const CORE = {
        styleUrl: 'https://tiles.openfreemap.org/styles/liberty',
        gsiUrl: 'https://msearch.gsi.go.jp/address-search/AddressSearch',
        nominatimUrl: 'https://nominatim.openstreetmap.org/search',
        walkRouteUrl: 'https://routing.openstreetmap.de/routed-foot/route/v1/driving/',
        carRouteUrl: 'https://routing.openstreetmap.de/routed-car/route/v1/driving/',
        intervalMs: 1100, // Nominatim・FOSSGIS とも 1秒1件まで
        metersPerMinute: 80,
        credit: '© OpenStreetMap contributors',
        creditLong: '地図データ © OpenStreetMap contributors（openstreetmap.org/copyright）／ 地図表示 OpenFreeMap © OpenMapTiles',
        mapLibreJs: 'https://cdnjs.cloudflare.com/ajax/libs/maplibre-gl/4.7.1/maplibre-gl.min.js',
        mapLibreCss: 'https://cdnjs.cloudflare.com/ajax/libs/maplibre-gl/4.7.1/maplibre-gl.min.css',
    };

    const sleep = ms => new Promise(r => setTimeout(r, ms));

    // ---------- 問い合わせの間隔と保存（同じ問い合わせを繰り返さない） ----------
    const lastAt = {};
    async function throttled(host, fn) {
        const wait = (lastAt[host] || 0) + CORE.intervalMs - Date.now();
        if (wait > 0) await sleep(wait);
        lastAt[host] = Date.now();
        return fn();
    }
    function cacheGet(key) {
        try { const v = sessionStorage.getItem('shuhenOsm:' + key); return v ? JSON.parse(v) : undefined; } catch (e) { return undefined; }
    }
    function cachePut(key, value) {
        try { sessionStorage.setItem('shuhenOsm:' + key, JSON.stringify(value)); } catch (e) { /* 保存できなくても動く */ }
    }

    function walkMinutes(meters) {
        return Math.max(1, Math.ceil(meters / CORE.metersPerMinute - 1e-9));
    }

    function haversine(a, b) {
        const R = 6371000, toR = d => d * Math.PI / 180;
        const dLat = toR(b.lat - a.lat), dLng = toR(b.lng - a.lng);
        const h = Math.sin(dLat / 2) ** 2 + Math.cos(toR(a.lat)) * Math.cos(toR(b.lat)) * Math.sin(dLng / 2) ** 2;
        return 2 * R * Math.asin(Math.sqrt(h));
    }

    function boxAround(lat, lng, km) {
        const dLat = km / 111;
        const dLng = km / (111 * Math.cos(lat * Math.PI / 180));
        return [lng - dLng, lat + dLat, lng + dLng, lat - dLat];
    }

    // ---------- 位置を探す ----------
    async function gsiAddress(addr) {
        const key = 'gsi:' + addr;
        const hit = cacheGet(key);
        if (hit !== undefined) return hit;
        let out = null;
        try {
            const res = await fetch(`${CORE.gsiUrl}?q=${encodeURIComponent(addr)}`);
            if (res.ok) {
                const data = await res.json();
                if (data && data[0]) {
                    const [lng, lat] = data[0].geometry.coordinates;
                    out = { lat: Number(lat), lng: Number(lng), label: data[0].properties.title, source: '国土地理院 住所検索' };
                }
            }
        } catch (e) { out = null; }
        cachePut(key, out);
        return out;
    }

    async function nominatim(q, box) {
        const key = 'nom:' + q + '|' + (box ? box.map(v => v.toFixed(4)).join(',') : '');
        const hit = cacheGet(key);
        if (hit !== undefined) return hit;
        const p = new URLSearchParams({ q, format: 'jsonv2', limit: '1', countrycodes: 'jp', 'accept-language': 'ja' });
        if (box) { p.set('viewbox', box.join(',')); p.set('bounded', '1'); }
        const res = await throttled('nominatim', () => fetch(`${CORE.nominatimUrl}?${p}`));
        if (!res.ok) throw new Error(`住所検索に失敗しました（${res.status}）`);
        const data = await res.json();
        const out = data[0] ? { lat: Number(data[0].lat), lng: Number(data[0].lon), label: data[0].display_name, source: 'Nominatim（OSM）' } : null;
        cachePut(key, out);
        return out;
    }

    // 住所: 国土地理院（地番まで当たりやすい）→ Nominatim
    async function geocodeAddress(addr) {
        const g = await gsiAddress(addr);
        if (g) return g;
        return nominatim(addr);
    }

    // 施設: 物件のまわり（徒歩 2.5km・車 15km）だけで探す
    async function findPlace(query, near, km) {
        if (!query) return null;
        return nominatim(query, boxAround(near.lat, near.lng, km || 2.5));
    }

    // ---------- 徒歩の道のり ----------
    async function route(from, to, kind) {
        const base = kind === 'car' ? CORE.carRouteUrl : CORE.walkRouteUrl;
        const key = `route:${kind || 'walk'}:${from.lat.toFixed(6)},${from.lng.toFixed(6)};${to.lat.toFixed(6)},${to.lng.toFixed(6)}`;
        const hit = cacheGet(key);
        if (hit !== undefined && hit !== null) return hit;
        try {
            const res = await throttled('fossgis', () => fetch(`${base}${from.lng},${from.lat};${to.lng},${to.lat}?overview=full&geometries=geojson`));
            if (!res.ok) throw new Error(String(res.status));
            const data = await res.json();
            const r = data.routes && data.routes[0];
            if (!r) throw new Error('no route');
            const out = {
                meters: r.distance,
                minutes: kind === 'car' ? Math.max(1, Math.ceil(r.duration / 60)) : walkMinutes(r.distance),
                path: r.geometry.coordinates.map(([lng, lat]) => ({ lat, lng })),
                approx: false,
            };
            cachePut(key, out);
            return out;
        } catch (e) {
            // 経路が取れないときは直線×1.25 の概算（紙面では「約」を付ける）
            const m = haversine(from, to) * 1.25;
            return { meters: m, minutes: kind === 'car' ? Math.max(1, Math.ceil(m / 400)) : walkMinutes(m), path: null, approx: true };
        }
    }

    // 表示する分数: 本人が決めた値（display）があればそれ、無ければ測った値。show=false なら出さない
    function displayMinutes(row) {
        if (row.showMinutes === false) return '';
        if (row.displayMinutes != null && String(row.displayMinutes).trim() !== '') {
            const v = String(row.displayMinutes).trim();
            return /^\d+$/.test(v) ? `${row.kind === 'car' ? '車' : '徒歩'}${v}分` : v;
        }
        if (row.minutes == null) return '';
        return `${row.kind === 'car' ? '車' : '徒歩'}${row.minutesApprox ? '約' : ''}${row.minutes}分`;
    }

    // ---------- 地図（文字なしの土台） ----------
    let mapLibreLoading = null;
    function loadMapLibre() {
        if (global.maplibregl) return Promise.resolve(global.maplibregl);
        if (mapLibreLoading) return mapLibreLoading;
        mapLibreLoading = new Promise((resolve, reject) => {
            const css = document.createElement('link');
            css.rel = 'stylesheet';
            css.href = CORE.mapLibreCss;
            document.head.appendChild(css);
            const s = document.createElement('script');
            s.src = CORE.mapLibreJs;
            s.onload = () => resolve(global.maplibregl);
            s.onerror = () => reject(new Error('地図の部品（MapLibre）を読み込めませんでした'));
            document.head.appendChild(s);
        });
        return mapLibreLoading;
    }

    let styleCache = null;
    async function labelFreeStyle() {
        if (styleCache) return JSON.parse(JSON.stringify(styleCache));
        const res = await fetch(CORE.styleUrl);
        if (!res.ok) throw new Error('地図のスタイルを取得できませんでした');
        const style = await res.json();
        // 文字・アイコンの層を全部外す（地名・店名を地図に焼き込まない）
        style.layers = style.layers.filter(l => l.type !== 'symbol');
        styleCache = style;
        return JSON.parse(JSON.stringify(style));
    }

    async function createMap(container, opts) {
        const ml = await loadMapLibre();
        const style = await labelFreeStyle();
        const map = new ml.Map({
            container,
            style,
            center: opts && opts.center ? [opts.center.lng, opts.center.lat] : [136.9066, 35.1815],
            zoom: (opts && opts.zoom) || 15,
            attributionControl: false,
            preserveDrawingBuffer: true, // 書き出し（画像保存）に使う
            pixelRatio: Math.max(2, global.devicePixelRatio || 1),
        });
        map.addControl(new ml.AttributionControl({ compact: false, customAttribution: CORE.credit }), 'bottom-right');
        map.addControl(new ml.NavigationControl({ showCompass: false }), 'top-left');
        await new Promise(r => (map.loaded() ? r() : map.once('load', r)));
        return map;
    }

    function pinElement(label, color, size) {
        const s = size || 28;
        const el = document.createElement('div');
        el.style.cssText = `width:${s}px;height:${s}px;border-radius:50%;background:${color};color:#fff;font:700 ${Math.round(s * 0.46)}px sans-serif;display:flex;align-items:center;justify-content:center;border:2px solid #fff;box-shadow:0 1px 3px rgba(0,0,0,.4);cursor:grab`;
        el.textContent = label;
        return el;
    }

    function fitTo(map, points, pad) {
        map.resize(); // 隠れていた枠が表示された直後でも、今の大きさで合わせる
        const ok = points.filter(p => p && p.lat != null);
        if (!ok.length) return;
        let w = Infinity, s = Infinity, e = -Infinity, n = -Infinity;
        for (const p of ok) { w = Math.min(w, p.lng); e = Math.max(e, p.lng); s = Math.min(s, p.lat); n = Math.max(n, p.lat); }
        if (w === e && s === n) { map.jumpTo({ center: [w, s], zoom: 16 }); return; }
        map.fitBounds([[w, s], [e, n]], { padding: pad == null ? 60 : pad, duration: 0, maxZoom: 17 });
    }

    function setRouteLine(map, id, path, color) {
        const data = { type: 'FeatureCollection', features: path && path.length ? [{ type: 'Feature', geometry: { type: 'LineString', coordinates: path.map(p => [p.lng, p.lat]) }, properties: {} }] : [] };
        if (map.getSource(id)) { map.getSource(id).setData(data); return; }
        map.addSource(id, { type: 'geojson', data });
        map.addLayer({ id, type: 'line', source: id, paint: { 'line-color': color || '#c8553d', 'line-width': 4, 'line-dasharray': [1.5, 1.5] }, layout: { 'line-cap': 'round' } });
    }

    // 地図の今の表示を画像にする（土台だけ。出典を右下に入れる）
    async function snapshotBase(map) {
        await new Promise(r => (map.loaded() && map.areTilesLoaded() ? r() : map.once('idle', r)));
        const src = map.getCanvas();
        const c = document.createElement('canvas');
        c.width = src.width; c.height = src.height;
        const ctx = c.getContext('2d');
        ctx.drawImage(src, 0, 0);
        const u = c.width / 760;
        ctx.font = `${11 * u}px sans-serif`;
        const t = CORE.credit;
        const tw = ctx.measureText(t).width;
        ctx.fillStyle = 'rgba(255,255,255,0.85)';
        ctx.fillRect(c.width - tw - 12 * u, c.height - 18 * u, tw + 12 * u, 18 * u);
        ctx.fillStyle = '#333'; ctx.textAlign = 'right'; ctx.textBaseline = 'middle';
        ctx.fillText(t, c.width - 6 * u, c.height - 9 * u);
        return { canvas: c, project: (lat, lng) => { const p = map.project([lng, lat]); const k = c.width / map.getCanvas().clientWidth; return [p.x * k, p.y * k]; } };
    }

    // 文字を直せる SVG（土台は画像、ピン・施設名・分数・出典は <text>）
    function buildEditableSvg(snap, pins) {
        const W = snap.canvas.width, H = snap.canvas.height, u = W / 760;
        const e = s => String(s ?? '').replace(/[&<>"]/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c]));
        const parts = [`<svg xmlns="http://www.w3.org/2000/svg" xmlns:xlink="http://www.w3.org/1999/xlink" viewBox="0 0 ${W} ${H}" width="${W}" height="${H}" font-family="'Hiragino Sans','Noto Sans JP',sans-serif">`,
            `<image id="base-map" href="${snap.canvas.toDataURL('image/png')}" x="0" y="0" width="${W}" height="${H}"/>`, '<g id="pins">'];
        for (const p of pins) {
            const [x, y] = snap.project(p.lat, p.lng);
            parts.push(`<g id="pin-${e(p.no)}"><circle cx="${x.toFixed(1)}" cy="${y.toFixed(1)}" r="${13 * u}" fill="${p.color}" stroke="#fff" stroke-width="${2.5 * u}"/><text x="${x.toFixed(1)}" y="${(y + 5 * u).toFixed(1)}" font-size="${14 * u}" font-weight="bold" fill="#fff" text-anchor="middle">${e(p.no)}</text></g>`);
        }
        parts.push('</g><g id="labels">');
        for (const p of pins) {
            if (!p.label) continue;
            const [x, y] = snap.project(p.lat, p.lng);
            parts.push(`<g id="label-${e(p.no)}"><text class="name" x="${(x + 18 * u).toFixed(1)}" y="${(y - 2 * u).toFixed(1)}" font-size="${13 * u}" font-weight="bold" fill="#333" stroke="#fff" stroke-width="${4 * u}" paint-order="stroke">${e(p.label)}</text>`
                + (p.sub ? `<text class="minutes" x="${(x + 18 * u).toFixed(1)}" y="${(y + 14 * u).toFixed(1)}" font-size="${11.5 * u}" fill="#2f6f8f" stroke="#fff" stroke-width="${4 * u}" paint-order="stroke">${e(p.sub)}</text>` : '') + '</g>');
        }
        parts.push(`</g><text id="credit" x="${W - 6 * u}" y="${H - 24 * u}" font-size="${10 * u}" text-anchor="end" fill="#333" stroke="#fff" stroke-width="${3 * u}" paint-order="stroke">${e(CORE.credit)}</text></svg>`);
        return parts.join('\n');
    }

    function download(name, blob) {
        const a = document.createElement('a');
        a.href = URL.createObjectURL(blob);
        a.download = name;
        a.click();
        setTimeout(() => URL.revokeObjectURL(a.href), 2000);
    }

    global.ShuhenOsm = {
        CORE, walkMinutes, haversine, boxAround, geocodeAddress, gsiAddress, nominatim, findPlace, route,
        displayMinutes, loadMapLibre, createMap, pinElement, fitTo, setRouteLine, snapshotBase, buildEditableSvg, download,
    };
})(window);
