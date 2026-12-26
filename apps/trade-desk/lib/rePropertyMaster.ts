/** ③-C 物件マスタ最小揃え（写し）。正本: config/kurashift_re_property_master.yaml */

export type RePropertyBook = {
  bodyPriceJpy: number | null;
  buildingJpy: number | null;
  equipmentJpy: number | null;
  landJpy: number | null;
  buildingYears: number | null;
  equipmentYears: number | null;
  /** estimated=按分概算 / tax_return=申告・決算 / confirmed=突合済 */
  allocation: "estimated" | "confirmed" | "tax_return" | null;
  /** 申告の建物本年償却（円）。あれば PL は定額計算より優先 */
  annualDepBuildingJpy: number | null;
  annualDepEquipmentJpy: number | null;
  note: string | null;
};

export type RePropertyMaster = {
  id: string;
  name: string;
  owner: string;
  ownerEntity: string;
  /** personal | corporate */
  entity: "personal" | "corporate";
  acquired: string;
  /** book の建物の額が取得価額でなく、この日の簿価である時だけ入れる */
  bookAsOf?: string;
  /** 7桁ハイフン付き（例: 462-0834） */
  postalCode: string;
  address: string;
  /** Notion「所有物件関係」DB_物件情報の鍵番号。取得時だけ入る（null は「なし」、無しは未取得）。ここに番号を書かない */
  keyNumber?: number | null;
  matchNames: string[];
  roomsExpected: number;
  managers: string[];
  loanIds: string[];
  book: RePropertyBook | null;
  /** 物件紐づけ用ヒント（口座・摘要） */
  matchHints: string[];
};

export const RE_PROPERTY_MASTER: RePropertyMaster[] = [
  {
    id: "grandole-i",
    name: "Grandole志賀本通Ⅰ",
    owner: "法人",
    ownerEntity: "リビングサポート松",
    entity: "corporate",
    acquired: "2025-02-28",
    bookAsOf: "2025-05-31",
    postalCode: "462-0834",
    address: "愛知県名古屋市北区長田町4丁目69番地5",
    matchNames: [
      "Grandole志賀本通I",
      "02_Grandole志賀本通I",
      "Grandole志賀本通Ⅰ",
    ],
    roomsExpected: 8,
    managers: ["LEAF", "Tcell"],
    loanIds: ["orix-g1-corp"],
    book: {
      bodyPriceJpy: 68_532_000,
      buildingJpy: 30_956_040,
      equipmentJpy: null,
      landJpy: 37_073_217,
      buildingYears: 12,
      equipmentYears: null,
      allocation: "tax_return",
      annualDepBuildingJpy: null,
      annualDepEquipmentJpy: null,
      note:
        "第1期BS（knees bee提出用サマリー）建物30,956,040／土地37,073,217。耐用はⅡと同型の中古定額目安12年。申告書一式は画像PDFのため償却明細は未OCR",
    },
    matchHints: ["grandole", "志賀本通", "Ⅰ", "I", "アパート経営"],
  },
  {
    id: "grandole-ii",
    name: "Grandole志賀本通Ⅱ",
    owner: "個人",
    ownerEntity: "松野真治",
    entity: "personal",
    acquired: "2022-09",
    postalCode: "462-0834",
    address: "愛知県名古屋市北区長田町4丁目69番地5",
    matchNames: [
      "Grandole志賀本通II",
      "01_Grandole志賀本通II",
      "Grandole志賀本通Ⅱ",
    ],
    roomsExpected: 8,
    managers: ["ホームプランナー"],
    loanIds: ["orix-g2-pers"],
    book: {
      bodyPriceJpy: 69_800_000,
      buildingJpy: 32_119_650,
      equipmentJpy: null,
      landJpy: 37_680_350,
      buildingYears: 12,
      equipmentYears: null,
      allocation: "tax_return",
      annualDepBuildingJpy: 2_698_051,
      annualDepEquipmentJpy: null,
      note:
        "令和7年分収支内訳書。建物取得32,119,650・定額0.08412・本年償却2,698,051。土地=本体−建物",
    },
    matchHints: ["grandole", "志賀本通", "Ⅱ", "II"],
  },
  {
    id: "caramel",
    name: "キャラメル",
    owner: "個人",
    ownerEntity: "松野真治",
    entity: "personal",
    acquired: "2025-12-26",
    postalCode: "459-8008",
    address: "愛知県名古屋市緑区文久山418",
    matchNames: ["キャラメル", "03_キャラメル"],
    roomsExpected: 4,
    managers: ["Tcell"],
    loanIds: ["shiga-caramel", "shiga-caramel-cost"],
    book: {
      bodyPriceJpy: 46_000_000,
      buildingJpy: 21_090_413,
      equipmentJpy: null,
      landJpy: 24_909_587,
      buildingYears: 19,
      equipmentYears: null,
      allocation: "tax_return",
      annualDepBuildingJpy: 1_121_799,
      annualDepEquipmentJpy: null,
      note:
        "令和7年分収支内訳書。建物取得21,090,413・定額0.05319（≈19年）。年償却は通年換算。土地=本体−建物。取得2025-12のため令和7は月割のみ",
    },
    matchHints: ["キャラメル", "caramel", "文久山"],
  },
];

export type LoanLike = {
  id: string;
  name: string | null;
  tags?: string[] | null;
  payload?: Record<string, unknown> | null;
  category_major?: string | null;
};

/** 物件 id に紐づくローン（プライベート借入は除外） */
export function loansForProperty<T extends LoanLike>(
  propertyId: string,
  loans: T[]
): T[] {
  const master = RE_PROPERTY_MASTER.find((p) => p.id === propertyId);
  const wanted = new Set(master?.loanIds || []);
  return loans.filter((loan) => {
    if (wanted.has(loan.id)) return true;
    const payload = (loan.payload || {}) as Record<string, unknown>;
    const pid = String(payload.propertyId || payload.property_id || "");
    if (pid === propertyId) {
      const major = String(loan.category_major || "");
      if (major === "その他" || major === "プライベート") return false;
      return true;
    }
    const tags = (loan.tags || []).map(String);
    return tags.includes(propertyId);
  });
}

export function getRePropertyMaster(id: string): RePropertyMaster | null {
  return RE_PROPERTY_MASTER.find((p) => p.id === id) || null;
}

/** Notion 行タイトルから物件 id。II を I より先に照合する */
export function matchPropertyIdByNotionName(name: string): string | null {
  const n = (name || "").trim();
  if (!n) return null;
  const isII =
    /志賀本通\s*II/i.test(n) ||
    /志賀本通Ⅱ/.test(n) ||
    /Grandole.*II/i.test(n);
  const order = ["grandole-ii", "grandole-i", "caramel"] as const;
  for (const id of order) {
    const info = RE_PROPERTY_MASTER.find((p) => p.id === id);
    if (!info) continue;
    const names = [info.name, ...info.matchNames];
    const hit = names.some((m) => n === m || n.includes(m) || m.includes(n));
    if (!hit) continue;
    if (id === "grandole-i" && isII) continue;
    if (id === "grandole-ii" && !isII) continue;
    return id;
  }
  return null;
}

/** 物件マスタの上に Notion 取得分の鍵番号を載せる */
export function applyLiveKeyNumbers(
  rows: RePropertyMaster[],
  keys: Record<string, number | null>
): RePropertyMaster[] {
  return rows.map((p) =>
    Object.prototype.hasOwnProperty.call(keys, p.id)
      ? { ...p, keyNumber: keys[p.id] ?? null }
      : p
  );
}

/** 郵便番号を 〒123-4567 形式にする */
export function fmtPostalCode(code: string | null | undefined): string {
  const raw = (code || "").trim();
  if (!raw) return "—";
  const digits = raw.replace(/\D/g, "");
  if (digits.length === 7) return `〒${digits.slice(0, 3)}-${digits.slice(3)}`;
  if (raw.startsWith("〒")) return raw;
  return `〒${raw}`;
}

/** 鍵番号の表示。null は Notion に番号が無い、undefined は取得できていない */
export function fmtKeyNumber(n: number | null | undefined): string {
  if (n === undefined) return "取得できません";
  if (n === null || Number.isNaN(n)) return "なし";
  return String(n);
}

export function formatMasterLocation(
  p: Pick<RePropertyMaster, "postalCode" | "address">
): string {
  return `${fmtPostalCode(p.postalCode)} ${p.address}`.trim();
}
