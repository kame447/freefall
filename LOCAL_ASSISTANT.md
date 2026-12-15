# Freefall 日本語音声版を Mac で動かす

[概要](README.md) · [呼び名と操作ガイドの作り方](CUSTOMIZE_JA.md) · [推論サーバーの接続](INFERENCE_JA.md)

「フリー、メモを開いて」から試します。アプリ起動は Mac 内で完結するので、GPU サーバーも有料 API キーも不要です。画面の説明や複数手順の計画は、別途設定する推論先を使います。

> この手順の対象は [feature/local-assistant](https://github.com/kame447/freefall/tree/feature/local-assistant) です。実験的な個人フォークです。上流の配布アプリや main のインストール手順とは異なります。

## 1. 準備する

- Apple Silicon の Mac、macOS 14 以降、Swift 6 以上の Command Line Tools、[uv](https://docs.astral.sh/uv/getting-started/installation/) を使用します。Intel Mac、Windows、Linux はこの音声クライアントの対象外です。
- 初回は依存パッケージ、Python 3.13、音声認識モデルをダウンロードします。安定した回線とディスクの空きを確保してください。
- すでに Freefall がある場合は先に終了してください。公式版とこの版は `~/Library/Application Support/Freefall/` を共有します。セットアップは `brain.json` を更新するので、既存の設定は先に別の場所へ控えてください。

ターミナルで確認します。

```sh
uname -m
xcode-select -p
swift --version
uv --version
say -v '?' | grep ja_JP
```

`arm64` が目安です。Command Line Tools がなければ `xcode-select --install` を実行して完了を待ちます。Homebrew を使っている場合は `brew install uv` で uv を入れられます。

## 2. 動画版をビルドする

```sh
git clone --branch feature/local-assistant --single-branch https://github.com/kame447/freefall.git freefall-ja
cd freefall-ja
./scripts/setup-lab.sh
```

[セットアップスクリプト](scripts/setup-lab.sh) はローカルの `.venv` を作り、[Qwen3-ASR-1.7B-8bit](https://huggingface.co/mlx-community/Qwen3-ASR-1.7B-8bit) を取得します。次に macOS の合成音声で呼びかけの見本を作り、Swift アプリをビルドします。見本作成に本人の録音は使いません。

最後に `Prepared app/build/Freefall.app` と出たら、同じターミナルで起動します。

```sh
open app/build/Freefall.app
```

アプリの起動後もリポジトリと `.venv` が必要です。フォルダを削除・移動しないでください。署名はローカル用です。ビルドし直すと macOS が再許可を求めることがあります。

## 3. 初回の画面で選ぶ

| 画面 | 最初にアプリ起動だけ試す場合 |
|---|---|
| 声で指示する | マイクを許可。文字入力だけなら「あとで」 |
| 画面の文字を読み取る | 「あとで」。必要になったら「画面収録」または「画面とシステムオーディオ録音」を許可 |
| 操作を許可する | クリックやキー入力を使うときにアクセシビリティを許可 |
| 推論サーバーに接続 | 「続ける」。ここでの configured 表示は接続成功を意味しません |
| 操作のプレビュー | サーバー未設定なら「スキップ」。接続済みなら機密情報を閉じてからプレビュー |
| 音声入力を試す | 実際の操作を許可する場合だけ「Driveで使い始める」 |

Drive は実際に Mac を操作します。初期設定完了後は起動ごとに稼働し、マイク待ち受けと画面読み取りが初期値でオンになります。以前に権限を与えたことがある場合も設定を確認してください。アプリ起動だけなら Settings → Privacy の「画面を読み取る」をオフにできます。

## 4. 最初の動作確認

1. メニューバーの入力欄に「メモを開いて」と入力します。メモが前面に出ればアプリ検索は動いています。
2. 「フリー、メモを開いて」と一息で話します。起動直後はモデル読み込みに時間がかかります。
3. 「フリー」とだけ呼び、「はい」の後に「日記って言ったらメモ」と話します。文字入力でも登録できます。
4. 「フリー、日記を開いて」で同じメモが開けば登録完了です。

登録済みアプリは呼びかけを省いた「メモを開いて」でも反応します。周囲の会話や動画にも反応する可能性があります。一般の質問は「フリー」への返答後に話します。

| やりたいこと | 操作 |
|---|---|
| 進行中の操作を止める | Esc を短い間隔で 2 回 |
| 待ち受けと画面取得を一時停止 | メニューの「Freefallを稼働」をオフ。再起動時は稼働に戻ります |
| 待ち受けを使わない | Settings → Voice で「『フリー』などで待ち受け」をオフ |
| 手動で話す | ⌥ + ⇧ + Space を長押し、またはマイクボタン |
| 完全に終了 | メニューから「終了」 |

## 5. 次に試すこと

- [いつもの呼び名やよく使う操作を登録する](CUSTOMIZE_JA.md)
- [画面を説明するモデルを接続する](INFERENCE_JA.md)

## 動かないとき

| 症状 | まず確かめること |
|---|---|
| セットアップ用スクリプトがない | `git branch --show-current` が `feature/local-assistant` か確認 |
| `say` で止まる | [見本作成に使う音声](scripts/build_wake_bank.py) は日本語の Kyoko、Eddy、Flo、Reed、Sandy、Rocko、Shelley。Mac の読み上げ音声の管理画面で不足分を追加し再実行 |
| 文字なら開くが声だと開かない | マイク権限と入力デバイスを確認。短い別名を付け、呼びかけと指示を分ける |
| 別名が効かない | まず正式名で試す。日本語と英字の違いは [Apps.md](CUSTOMIZE_JA.md) で補う |
| 接続できない | 他の Freefall を終了。`brain.json` の場所とローカルの 8765 番ポートを確認。SSH 推論先の 8000 番とは別です |
| 画面を読めない | Privacy、macOS の画面収録許可、アプリ再起動、[推論先の確認](INFERENCE_JA.md) の順で確認 |
| 操作が反応しない | 対象アプリを前面に出し、Drive と必要な権限を確認。入力監視を macOS が要求した場合はその内容も確認 |

## 更新する

Freefall を終了し、最初にクローンしたフォルダで実行します。自分でコードを変えている場合は先に変更を保存してください。

```sh
git branch --show-current
git pull --ff-only origin feature/local-assistant
./scripts/setup-lab.sh
open app/build/Freefall.app
```

## データの扱い

音声の認識と画面の文字認識は Mac 内で行います。マイクの生音声は送信しません。初期状態の SSH 接続は画像を送らず、推論に必要な指示、画面上の文字・座標、操作状況、説明時の専用ガイドを設定先へ送ります。[画像送信](INFERENCE_JA.md) を有効にすると、キャプチャした画面全体の画像も送信します。表示中の DM、通知、別ウィンドウの文字も含まれ得ます。秘密情報を表示したまま使わないでください。

呼び名、メモ、設定、履歴はリポジトリの外に保存されます。指示や本文がローカル履歴に残る場合があります。Issue には実名、DM、画面全体の画像、設定一式を貼らず、macOS・チップ・ブランチ・再現用の架空の文とエラーの該当部分だけを添えてください。

### 再ビルドで画面収録の許可が消える場合

アドホック署名では、ビルドが変わると macOS が別のコードとして扱います。同じMacで開発を続ける場合は、署名作成に同意したうえでリポジトリのルートから `FREEFALL_STABLE_SIGNING=1 app/scripts/bundle.sh` でビルドできます。初回だけFreefall専用のキーチェーンと署名を作り、以後は同じ署名を再利用します。証明書をシステムの信頼先には追加しません。配布・公証用ではありません。切り替え直後はシステム設定で画面収録など必要な許可を再設定し、Freefallを終了して開き直してください。
