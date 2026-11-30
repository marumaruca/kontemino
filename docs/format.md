# プロジェクトファイルの仕様(format version 3)

kontemino の2つのアプリ(制作アプリ・脚本アプリ)は、このファイル形式だけでつながる。形式を変えるときはユーザーの承認を得て、この文書と読み込み時の移行処理を同時に更新する。

## .zip の中身

```
project.json              プロジェクト本体(必須)
vectors/<panelId>.json    パネルの絵(ベクター)。絵のないパネルは省略。zip内では deflate 圧縮
images/<panelId>.png      パネルの下絵(1920×1080 の PNG、画像は中央にレターボックス配置)。任意
audio/<assetId>.<ext>     音声素材の元ファイル(読み込んだバイト列そのまま)
```

読み込み側は `project.json` をフォルダの深さに関係なく探し、その場所を基準に他のファイルを探す。zip は無圧縮(stored)と deflate の両方を読めること。

## project.json

```json
{
  "app": "konte-desk",
  "version": 3,
  "title": "作品タイトル",
  "fps": 24, "width": 1920, "height": 1080,
  "overlay": { "cut": true, "tc": true, "dialogue": true, "action": true },
  "cuts": [
    { "id": "c...", "panels": [
      { "id": "c...", "frames": 72, "action": "アクションメモ", "dialogue": "台詞" }
    ] }
  ],
  "audio": {
    "tracks": [
      { "mute": false, "clips": [ { "id": "c...", "asset": "c...", "start": 48, "offset": 12, "length": 60, "gain": 1 } ] },
      { "mute": false, "clips": [] }
    ],
    "assets": [ { "id": "c...", "name": "表示名", "type": "audio/wav", "ext": "wav", "dur": 2.5 } ]
  }
}
```

| 項目 | 意味・制約 |
| --- | --- |
| `app` | 常に `"konte-desk"`(旧名。互換性のため変えない) |
| `version` | 形式の版。現在 3 |
| `overlay` | MP4・プレビューに焼き込む情報(カット番号・タイムコード・台詞・アクションメモ) |
| `cuts[]` | カットの並び。カット尺 = `panels[].frames` の合計 |
| `cuts[].panels[]` | 1枚以上。`frames` はコマ数(24fps)で1以上の整数。タイムラインのドラッグは6の倍数に丸めるが、値としては任意の整数を許す |
| id | `/^[\w-]{1,64}$/`。パネルidはプロジェクト内で一意(絵のファイル名になる) |
| `audio.tracks` | 常に2本(A1・A2) |
| clip `start` | タイムライン上の開始コマ(0以上) |
| clip `offset` | 素材の頭から削ったコマ数(0以上) |
| clip `length` | 使う長さのコマ数(1以上、`offset + length` は素材の長さ以下) |
| clip `gain` | 音量倍率 0〜2 |
| `audio.assets` | 参照されている素材だけを保存。`ext` は zip 内のファイル名に使う |

秒+コマ表記は `Math.floor(frames / 24)` + `frames % 24`。

## vectors/<panelId>.json

```json
{ "v": 1, "unit": "px@1920x1080",
  "line": [ { "c": "#1b1f24", "p": [x, y, r, x, y, r, ...] } ],
  "fill": [ { "c": "#c4c9cf", "p": [...], "g": "k3x9a2b" } ] }
```

- `line` は線の層、`fill` は塗りの層。描画順は 下絵 → fill → line、配列の順に重ねる。
- `p` は点の並び。座標は 1920×1080 の画面のピクセル(画面外も可)、`r` はその点の線の半径(ピクセル、筆圧込み)。保存時に x・y は 0.05、r は 0.01 単位に丸める。
- 線の描き方: 中心線を1-2-1で軽く平滑化 → Catmull-Rom で補間 → 各点の半径で左右にオフセットした輪郭を丸い端で閉じて塗る。鋭い角(約70°以上)で輪郭を分ける。
- `g`(任意): 消しゴムで細い線の束に分割された塗りの、元の1本を示すid。投げ縄で一部を囲んだとき、同じ `g` で接しているものをまとめて選ぶのに使う。
- 色は `#rrggbb`。現行パレット: `#1b1f24` 黒, `#5c636b` グレー, `#c4c9cf` 薄いグレー, `#d6453d` 赤, `#e8892f` オレンジ, `#3d9a50` 緑, `#3f8fd8` 水色, `#2b4fb8` 青。

## 旧形式からの移行(読み込み時に自動)

- version 2 以前(`cuts[]` に `frames`/`action`/`dialogue` があり `panels` がない): 各カットをパネル1枚のカットにする。パネルidは旧カットidをそのまま使う(絵のファイル名が一致する)。
- version 1(`images/<id>.png` に描いた絵がラスターで入っている): その画像を下絵として読み込む。
- `audio` がなければ空の2トラックを作る。素材ファイルが見つからないクリップは捨てる。

## 端末内の自動保存(参考)

IndexedDB `konte-desk`(DB version 3): `meta`(`project` = project.json の文字列、`unsavedFile`)、`vectors`(panelId → `{line, fill}`、`p` は Float32Array)、`images`(panelId → Blob)、`audio`(assetId → Blob)。ツール設定は localStorage `konte.tools`。どちらもURL(オリジン)ごとに分かれる。

## 担当(案) — 2アプリ構成

| データ | 書き換えるアプリ | 備考 |
| --- | --- | --- |
| カット・パネルの構成と尺、絵(vectors・images)、アクションメモ | 制作アプリ | |
| 脚本(今後追加: マークダウン)、音声素材の録音・生成と管理 | 脚本アプリ | 形式は脚本アプリ着手時に提案 |
| 台詞 | 未決定 | 脚本から流し込むか、制作アプリで書くか要相談 |
| 音声クリップの配置(tracks) | 未決定 | 現状は制作アプリで配置 |
| 出力設定(制作会社ごとのフォーマット) | 脚本アプリ | 今後追加 |

読む側は、自分の知らない項目を消さずに保存し直すこと(相手のアプリが追加した項目を壊さないため)。現行の制作アプリはこれを満たしていない(知らない項目は保存時に落ちる)ので、脚本アプリの形式を決める際にあわせて対応する。
