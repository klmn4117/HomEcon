# 共有家計簿

レシートを撮って家計簿に登録し、月ごとの支出と立替精算を家族で共有できます。OCRはサーバーPCで実行します。

## セットアップ

サーバーPCは Windows x64 または macOS（Apple Silicon）。Git、`uv`、Node.js 24 LTS、pnpm 11 が必要です。

```sh
git clone https://github.com/klmn4117/home-economics-manage.git
cd home-economics-manage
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

スマホなど別端末から使う場合は [LAN・HTTPS設定](deploy/README.md) を参照してください。
