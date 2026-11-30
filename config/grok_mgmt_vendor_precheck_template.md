# S9 管理会社 — 事前確認メール（承認テンプレ）

2026-08-27 松野承認。ギガファイル便は使わない。  
**2026-08-27 更新**: 本文に Drive フォルダ URL を載せる（`precheck.property_folder_url` / `precheck.common_folder_url`）。欠けていればその行だけ省略。URL 捏造禁止。

S9 は **会社名とレーン（area_phrase）・Drive URL の差し替えのみ**。本文の質問は改変禁止。

## 件名

| lane | 件名 |
|---|---|
| `kita_shiga` | `【空室対策のご相談】名古屋市北区にアパートを所有している松野です` |
| `midori_caramel` | `【空室対策のご相談】名古屋市緑区にアパートを所有している松野です` |

## 本文

```
{会社名} 御中

お世話になります。
{area_phrase}にアパートを所有している松野です。

現在は満室で運営しております。今後空室が出た際の一般媒介と、物件管理の相談先を探しており、ご連絡しました。

差し支えなければ、次の2点だけご教示いただけますでしょうか。

1. 所有物件を入居希望者様へご紹介いただき、空室時に募集をかけていただくことは可能でしょうか
2. 戸別管理（部屋単位での管理委託）はご対応可能でしょうか

※当面は募集のご協力だけでも大変ありがたいです。

資料は次のフォルダをご覧ください。
物件フォルダ: {property_folder_url}
共通フォルダ: {common_folder_url}

松野真治
matsuno.estate@gmail.com
{owner_phone}
```

`{property_folder_url}` / `{common_folder_url}` は Jarvis `--next` の `precheck.*` を使う。空ならその行を省略（捏造しない）。
`{owner_phone}` は `precheck.owner_phone` を使う。空なら番号を推測せず、送らずに松野さんへ確認する。

## 差し替え表

| lane | `{area_phrase}` |
|---|---|
| `kita_shiga` | `名古屋市北区（志賀本通駅周辺）` |
| `midori_caramel` | `名古屋市緑区（キャラメル）` |

## 送らないもの（事前確認）

- 鍵番号の全文
- キャンペーン家賃の細目の大量列挙（空室本番メール側）
- ギガファイル便 URL

## 完了マーク例

```
--mark {id} --status contacted --note "precheck:{lane}"
```
