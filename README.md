# うち勘定

レシートを撮ってつける、複数人で使える家計簿です。集計だけしたいときも、立て替えた費用を精算したいときも使えます。画像の読み取りはサーバーPC内で行い、外部のOCRサービスには送信しません。

## 日々の使い方

1. **支出を登録**：「レシートを登録」から撮影・画像選択・手入力のいずれかを選びます。
2. **内容を確認して確定**：日付・店名・金額・カテゴリを確認します。合計だけでも、商品ごとの明細でも登録できます。
3. **月ごとに振り返る**：カテゴリごとの支出や前月との比較を確認します。各自が払う運用なら「別財布」を選ぶと立替精算もできます。

## 活用例

- **家族の生活費を見える化**：共通財布で、スーパーやドラッグストアのレシートを登録。食品と日用品を明細ごとに分けると、月ごとにどこへ使ったか見比べられます。
- **同居人との立替をまとめて精算**：別財布で、食材や電気代を払った人を記録。月ごとに人数や負担割合を設定すると、誰が誰にいくら払うかを確認できます。
- **写真がない支出や個人の出費も記録**：通販、家賃、光熱費は「画像なしで手入力」。趣味などはカテゴリの「家計に計上する」をオフにすれば、共同支出に混ぜず同じ画面で振り返れます。
- **サークルや小さなチームの立替**：別財布で、イベントの買い出しなどを記録。立替だけを担当した人は負担割合を0にすると、費用を分担せず、立て替えた分を受け取れます。

## セットアップ

サーバーPCは Windows x64 または macOS（Apple Silicon）。Git、`uv`、Node.js 24 LTS、pnpm 11 が必要です。初回は依存関係とOCRモデルをダウンロードします。

```sh
git clone https://github.com/klmn4117/HomEcon.git
cd HomEcon
```

### Windows（PowerShell）

```powershell
Copy-Item .env.example .env
.\run-local.ps1 -Action Prepare
.\run-local.ps1 -Action CreateAdmin
.\run-local.ps1
```

### macOS

```sh
cp .env.example .env
uv sync --python 3.12 --managed-python --extra ocr --frozen
uv run --no-sync --extra ocr --env-file .env python -m backend.local_run prepare
uv run --no-sync --extra ocr --env-file .env python -m backend.local_run create-admin --username admin --display-name 管理者
uv run --no-sync --extra ocr --env-file .env python -m backend.local_run serve
```

[家計簿を開く](http://127.0.0.1:8000/)から `admin` でログインします。初回に設定するパスワードは12文字以上です。2回目からは各OSの最後のコマンドだけで起動します。停止は Ctrl+C。

スマホなど別端末から使う場合は [LAN・HTTPS設定](deploy/README.md) を参照してください。更新・移行の前には [データのバックアップ](deploy/README.md#バックアップと更新) を取ってください。
