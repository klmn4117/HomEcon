# うち勘定

レシートでつける共有家計簿。写真を登録し、OCRの結果を確認して確定すると、月ごとの支出に反映されます。別財布では立替精算もできます。負担割合を0にすると、立替分を受け取りつつ、支払いの負担はありません。レシート画像の読み取りはサーバーPC内で行います。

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
