# うち勘定

レシートを撮ってつける、複数人で使える家計簿です。集計だけしたいときも、立て替えた費用を精算したいときも使えます。画像の読み取りはサーバーPC内で行い、外部のOCRサービスには送信しません。

## 日々の使い方

1. **支出を登録**：「レシートを登録」から撮影・画像選択・手入力のいずれかを選びます。
2. **内容を確認して確定**：日付・店名・金額・カテゴリを確認します。合計だけでも、商品ごとの明細でも登録できます。
3. **月ごとに振り返る**：カテゴリごとの支出や前月との比較を確認します。各自が払う運用なら「別財布」を選ぶと立替精算もできます。

## 活用例

- **家族の生活費を見える化**：共通財布で、スーパーやドラッグストアのレシートを登録。食品と日用品を明細ごとに分けると、月ごとにどこへ使ったか見比べられます。
- **月ごとに立替をまとめて精算**：別財布で、支払った人を記録。月ごとに人数や負担割合を設定すると、誰が誰にいくら払うかを確認できます。
- **写真がない支出や個人の出費も記録**：通販、家賃、光熱費は「画像なしで手入力」。趣味などはカテゴリの「家計に計上する」をオフにすれば、共同支出に混ぜず同じ画面で振り返れます。
- **サークルや小さなチームの立替**：別財布で、イベントの買い出しなどを記録。立替だけを担当した人は負担割合を0にすると、立て替えた分の受け取り金額を計算できます。

## アプリとしてインストール（PWA）

家計簿サーバーにアクセスできるブラウザーで、普段使う `/ui/` のURLを開きます。
別端末から使う場合は、家計簿サーバーに届く同じネットワークまたはTailscaleに接続し、
HTTPSのURLを使ってください。サーバーとブラウザーが同じ端末ならローカルホストでも使えます。

- **Android（Chrome）**。メニューから「アプリをインストール」または「ホーム画面に追加」を選びます。
- **iOS・iPadOS（Chrome）**。アドレスバー横の共有を開き、「ホーム画面に追加」が表示される環境では、その項目を選んで追加します。項目が見つからない場合はSafariで同じURLを開いてください。
- **iOS・iPadOS（Safari）**。共有から「ホーム画面に追加」を選び、「Webアプリとして開く」が表示されたらオンのまま追加します。
- **Windows・macOS（Chrome・Edge）**。メニューからサイトをアプリとしてインストールします。項目名や表示条件はブラウザーによって異なります。

ホーム画面からアプリとして初めて開いたときは、ブラウザーでログイン済みでも別途ログインしてください。
ログイン状態は開いているセッションの `sessionStorage` に保持するため、アプリを完全に終了した後は通常、再ログインが必要です。ブラウザーが前のセッションを復元した場合はログイン状態が残ることがあります。

利用中はサーバーに接続してください。オフライン利用・同期には対応しておらず、家計簿のAPI応答はHTTPキャッシュに保存しない設定です。
モバイル端末でのホーム画面への追加と、アプリ画面からのカメラ撮影・写真選択は実機未確認です。

[Chromeのインストール条件](https://web.dev/articles/install-criteria) /
[iPhone・iPadのChromeでホーム画面に追加](https://support.google.com/chrome/answer/9658361?co=GENIE.Platform%3DiOS&hl=ja) /
[Safariでホーム画面に追加（Apple公式）](https://support.apple.com/ja-jp/guide/ipad/ipad8f1f7a29/ipados)

## セットアップ

サーバーPCは Windows x64 または macOS（Apple Silicon）。初回はインターネット接続が必要です。

### 1. 配布ZIPを展開

[配布ページ](https://apps.gmizo.net/#homecon)から最新版のソースZIP（`HomEcon-<バージョン>.zip`）をダウンロードし、すべて展開してください。直接ダウンロードできない場合は、最新版の[リリースページ](https://github.com/klmn4117/HomEcon/releases/latest)にある Assets の「Source code (zip)」を選択してください。展開された `HomEcon-*` フォルダ（`README.md`、`.env.example`、`run-local.ps1` がある場所）を、以降のコマンドの実行場所にします。

Gitを使う場合は、ZIPの代わりに `git clone https://github.com/klmn4117/HomEcon.git` を実行し、`cd HomEcon` で移動しても構いません。ZIPの場合、Gitのインストールは不要です。

### 2. 必要なツールを準備

サーバーPCに次のツールをインストールしてください。すでに入っている場合は省略できます。

- [uv](https://docs.astral.sh/uv/getting-started/installation/)：Python環境と依存関係を管理します。Python 3.12はuvで用意するため、別途インストールする必要はありません。
- [Node.js 24](https://nodejs.org/en/download/archive/v24)：Windows x64またはmacOS Apple Silicon（ARM64）用のインストーラーを使用してください。
- [pnpm 11](https://pnpm.io/11.x/installation)：Node.jsのインストール後、端末で `npm install -g pnpm@11` を実行します（Windowsでは `npm.cmd install -g pnpm@11` でも可）。権限エラーが出る場合は、pnpmの公式手順で案内されているユーザー用の導入方法を使用してください。

インストール後は端末を開き直し、`uv --version`、`node --version`、`pnpm --version` で確認してください。

### 3. 初期設定と管理者登録

#### Windows（PowerShell）

展開先をPowerShellで開き、次の順に実行してください（初回のみ）。スクリプトの実行が制限されている場合は、公式配布ZIPから展開したものと確認したうえで `Unblock-File -LiteralPath .\run-local.ps1` を実行し、必要に応じて現在のPowerShellセッションだけ `Set-ExecutionPolicy -Scope Process -ExecutionPolicy RemoteSigned` を設定してください。端末全体の実行ポリシーを変更する必要はありません。組織が管理するPCでは管理者の方針に従ってください。

```powershell
if (-not (Test-Path .env)) { Copy-Item .env.example .env }
.\run-local.ps1 -Action Prepare
.\run-local.ps1 -Action CreateAdmin
.\run-local.ps1
```

#### macOS（ターミナル）

展開先をターミナルで開き、次の順に実行してください（初回のみ）。

```sh
[ -f .env ] || cp .env.example .env
uv sync --python 3.12 --managed-python --extra ocr --frozen
uv run --no-sync --extra ocr --env-file .env python -m backend.local_run prepare
uv run --no-sync --extra ocr --env-file .env python -m backend.local_run create-admin --username admin --display-name 管理者
uv run --no-sync --extra ocr --env-file .env python -m backend.local_run serve
```

管理者登録のコマンドでは、12文字以上のパスワードを2回入力します（入力中の文字は表示されません）。登録時はアプリを停止した状態にしてください。既定のユーザー名は `admin` です。すでに管理者を登録済みの場合、管理者登録は不要です。

初回の準備では依存関係をダウンロードし、Web画面とDBを用意します。初回のレシート読取時にはOCRモデルのダウンロードに時間がかかる場合があります。

### 4. ログイン

サーバーPCのブラウザで [家計簿を開く](http://127.0.0.1:8000/) から `admin` と設定したパスワードでログインします（ポート等を変更した場合は起動時に表示されるURLを使用）。一般ユーザーの追加、カテゴリ、財布モード、負担割合はログイン後に設定できます。

2回目からは上記の各OSの最後の起動コマンドだけで起動します。停止は Ctrl+C。

スマホなど別端末から使う場合は [LAN・HTTPS設定](deploy/README.md) を参照してください。更新・移行の前には [データのバックアップ](deploy/README.md#バックアップと更新) を取ってください。既存環境では `.env` およびデータを上書きせず、更新手順に従ってください。
