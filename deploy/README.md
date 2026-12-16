# 家計簿のHTTPS接続

家計簿とCaddyを同じサーバーで動かす例です。初回セットアップは[起動手順](../README.md#セットアップ)を参照してください。

## LAN内でポートに直接アクセスする

たとえばサーバーのLAN側IPが `192.168.1.10` の場合、`.env` を次のように設定してアプリを再起動します。

```dotenv
HOMECON_BIND_HOST=192.168.1.10
HOMECON_PORT=8000
HOMECON_BEHIND_PROXY=0
```

サーバーのファイアウォールで家庭内LANからの TCP 8000 を許可し、同じLANに接続した端末から `http://192.168.1.10:8000/` を開きます。HTTPによる直接接続ではログインと画像転送が暗号化されません。HTTPSで接続する場合は下記のCaddy構成を使います。


## CaddyでHTTPS接続する

1. 配備先で `.env.example` を `.env` にコピーします。`HOMECON_BEHIND_PROXY=1` にし、`HOMECON_PORT` にアプリの待ち受けポートを指定します。Caddyが同じPCにある場合、アプリは既定の `127.0.0.1` で待ち受けます。
2. `HOMECON_PUBLIC_HOST` に接続URLのホスト名、`HOMECON_HTTPS_PORT` にHTTPSのポートを指定します。既定は443です。`HOMECON_PROXY_BIND` には待ち受けるIPを指定します。複数のIPを使う場合は空白区切りで引用符に入れます。`HOMECON_PROXY_UPSTREAM` は転送先のホストで、既定は `127.0.0.1` です。転送先ポートには `HOMECON_PORT` が使われます。
3. `HOMECON_CERT_FILE` と `HOMECON_KEY_FILE` に、ホスト名に対応する証明書チェーンと秘密鍵のPEMファイルのパスを指定します。DNS-01を使う場合は、ドメイン側で証明書を発行・更新します。
4. 利用するネットワークのDNSでホスト名を設定し、利用端末にHTTPSへの接続を許可します。Tailscaleのみで使う場合は、TailnetのDNSとアクセスルールを設定して、CaddyをTailscale IPで待ち受けさせます。

リポジトリのルートから起動します。アプリとCaddyは別の端末セッションで実行します。

```powershell
.\run-local.ps1
caddy validate --config deploy/Caddyfile --adapter caddyfile --envfile .env
caddy run --config deploy/Caddyfile --adapter caddyfile --envfile .env
```

証明書やプロキシの設定を更新したら、同じ構成でCaddyを再起動します。許可した端末でURL、TLS証明書、ログイン、元画像を確認します。プロキシ経由の接続では、指定した信頼済みプロキシの転送ヘッダーが接続元ごとのログイン試行制限に使われます。

## バックアップと更新

アプリを停止してから、DBと参照中のレシート画像をバックアップします。

```powershell
.\run-local.ps1 -Action Backup
```

macOSでは次を実行します。

```sh
mkdir -p data/backups
uv run --no-sync --extra ocr --env-file .env python -m backend.local_run backup --output "data/backups/household-$(date +%Y%m%d-%H%M%S).zip"
```

`.env` やログインの署名鍵、HTTPSの証明書と秘密鍵はバックアップZIPに含まれません。必要に応じて別途保管してください。更新後は、同じ保存先を指定してセットアップの `Prepare` または `prepare` を実行してから起動します。
