# Log Analyzer Tool

![Screenshot](assets/screenshot.png)

## スクリーンショット

GUIで複数ファイルを選択し、プレビュー・集計結果・検索結果・処理ログをまとめて確認できます。

## 機能一覧

- `tkinter` ベースのGUI
- `.txt` `.log` `.csv` の複数ファイル選択
- 選択ファイルの内容プレビュー
- 複数キーワード検索
- `ERROR` `WARNING` `INFO` `DEBUG` `CRITICAL` の件数集計
- 日時を検出した行の時間帯別集計
- サマリー / 時間別 / 検索結果の表表示
- CSV一式保存
- Excel保存
- TXTレポート保存
- GUI上のエラー表示
- GUI上の処理ログ表示
- 元ファイルを変更しない読み取り専用設計

## インストール方法

```powershell
cd log_analyzer_tool
python -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt
python main.py
```

## 使い方

1. `ファイル選択` から `.txt` `.log` `.csv` を複数選びます。
2. 左の一覧からファイルを選ぶと右側にプレビューが出ます。
3. キーワード欄に検索語をカンマまたは改行区切りで入力します。
4. `解析実行` を押すとサマリー、時間別集計、検索結果が更新されます。
5. 必要に応じて `CSV保存` `Excel保存` `TXTレポート保存` を使います。

## 注意事項

- 巨大ファイルでも落ちにくいように基本は1行ずつ読み込みます。
- 検索結果一覧はメモリ保護のため最大 `50,000` 行まで保持します。
- CSV保存は `*_summary.csv` `*_time.csv` `*_search.csv` の3ファイルを出力します。
- 文字コードは `utf-8-sig` `utf-8` `cp932` `shift_jis` `latin-1` を順に試します。
- 元ファイルは読み取りのみで上書きしません。

## ライセンス

MIT License

## 今後の予定

- 正規表現検索モード
- 日付フォーマットの追加学習
- グラフ表示
- 検索条件の保存
- レベル別フィルタと並び替え強化
