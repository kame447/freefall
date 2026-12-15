# どのモデルに接続する？

[Mac の導入](LOCAL_ASSISTANT.md) · [自分用に設定する](CUSTOMIZE_JA.md)

最初は Mac だけでアプリ起動を試してください。画面について質問したくなったら、信頼できる GPU マシンに推論サーバーを用意します。

| やりたいこと | 推奨する構成 | 処理する場所 |
|---|---|---|
| 日本語で呼びかける・登録済みアプリを開く | セットアップに含まれる Qwen3-ASR 1.7B 8bit ＋ macOS のアプリ検索 | Apple Silicon Mac |
| アプリ名の候補を補う | インストール済みアプリ名との文字列比較（モデル不要） | Mac |
| 画面の質問や操作案内・複数手順の計画 | まずは vLLM ＋ Qwen/Qwen3-8B を候補に | SSH で接続する自分の推論マシン |

8B は日本語の指示と文字ベースの入力を試すための構成例です。最速・最高精度を保証する比較結果ではありません。空き GPU メモリ、コンテキスト長、同時利用数によって動作は変わります。公式の [Qwen モデルカード](https://huggingface.co/Qwen/Qwen3-8B) と [vLLM での配備](https://qwen.readthedocs.io/en/latest/deployment/vllm.html) も参照してください。

Mac 側の Apple Vision が画面を文字と位置に変換します。初期値では画像を送信しません。アイコンや図も判断させるには画像対応モデルと次の設定が必要です。

## 画面画像を使う場合

文字入力専用のモデルではこの設定は使えません。画像入力が有効なサーバーと、OpenAI 互換の image_url（JPEG の data URL）に対応する中継を用意してください。モデルが画像対応でもサーバーの画像機能がオフだと失敗します。

既存の Private/config.json に次の項目を追加します。host、model は例なので実際に運用している SSH 接続名とモデル ID に置き換えてください。

```json
{
  "host": "my-gpu",
  "model": "your-vision-model",
  "send_images": true
}
```

組み込み中継はSSH先の `127.0.0.1` だけにつなぎます。推論サーバーのポートが8000以外なら、`"inference_port": 9443` のように整数を設定します。
画面を使う場合は、画像付きOpenAI互換リクエスト（`image_url`）とSSEの両方に対応したサーバー・モデルを指定します。独自の認証付き中継を使う場合、その認証やポートは既存の中継側が管理します。設定ファイルにトークンを入れたり、推論ポートを外部公開したりする必要はありません。
`send_images` は任意で、既定はオフです。モデルの自動起動とは別の設定です。まず自動起動を使わず、すでに動いている推論サーバーへつないで確認してください。

- 有効にすると説明や判断のたびに、キャプチャした画面の JPEG が指定した SSH 先へ送られます。複数手順では繰り返し送ります。通知や別のウィンドウ、文字のマスキングでは隠せない内容も含まれます。信頼できるサーバーを使い、不要な画面は閉じてください。マイクの生音声は送信しません。
- 「フリー、画面見て、何が見える？」は説明用です。操作を実行しません。「フリー、右の青いボタンを押して」は操作の依頼です。まず機密情報のない画面で説明を確認してください。選択対象や位置を誤認することがあります。
- 画像の送信を止めるには send_images を false にするか項目を削除し、実行中のタスクを停止します。設定はリクエストごとに読みます。すべての画面取得を止める場合は Privacy の「画面を読み取る」をオフにします。
- アプリ起動、定型キー操作、アプリ名の候補提示は、画像推論や Mac 内の言語モデルを呼びません。よく使う名前は[呼び名として登録](CUSTOMIZE_JA.md)できます。

## 画面の説明・計画用の接続

### 1. 推論マシンでサーバーを準備する

以下は対応する NVIDIA GPU とドライバー、uv、Python 3、SSH がある Linux マシンでの例です。管理者の許可があるマシンだけで実行してください。すでに互換サーバーがある人は起動を重複させず、次の接続確認に進んでください。

```sh
uv venv --python 3.12 "$HOME/.venvs/freefall-vllm"
source "$HOME/.venvs/freefall-vllm/bin/activate"
uv pip install vllm --torch-backend=auto
vllm serve Qwen/Qwen3-8B --host 127.0.0.1 --port 8000 --max-model-len 16384
```

[環境別のインストール手順](https://docs.vllm.ai/en/latest/getting_started/installation/gpu/) を確認してください。初回はモデル取得が必要です。メモリ不足なら小さいモデルや対応する量子化版を検討し、下の model も合わせます。起動したターミナルはそのままにします。8000 番の外部公開は不要です。共有マシンでは他のローカル利用者も接続し得るため、管理者の運用ルールに従ってください。

### 2. Mac から SSH 接続を確認する

以下の `my-gpu` は例です。自分の SSH 接続名に置き換えます。すでに接続できるホストがあればその名前を使えます。例として Mac の `~/.ssh/config` には次のような項目を追加します。

```text
Host my-gpu
    HostName gpu.example.org
    User your-user
```

初回接続ではホスト鍵の指紋を管理者が示した値と照合します。アプリは対話入力なしの SSH を使います。次の 2 行目がパスワード入力なしで成功することを確認します。

```sh
ssh my-gpu 'python3 --version'
ssh -T -o BatchMode=yes -o StrictHostKeyChecking=yes my-gpu 'curl -fsS http://127.0.0.1:8000/v1/models'
```

ここでの `127.0.0.1` は SSH 接続先です。返ってきた `data` の中の `id` が設定の model に対応します。標準リレーには推論先の Python 3 が必要です。curl は接続確認用です。

### 3. Mac に設定を置く

```sh
mkdir -p "$HOME/Library/Application Support/Freefall/Private"
nano "$HOME/Library/Application Support/Freefall/Private/config.json"
```

新規なら下の JSON を貼り付けます。既存なら host と model の 2 項目を追加・更新し、hotwords は残します。旧版の resolver は不要です。nano では Control + O、Return で保存し、Control + X で終了します。

```json
{
  "host": "my-gpu",
  "model": "Qwen/Qwen3-8B"
}
```

host は SSH の接続名です。URL、パスワード、API キーは書きません。Mac の Freefall をいったん終了し、リポジトリのルートから再起動します。

```sh
.venv/bin/python -m json.tool "$HOME/Library/Application Support/Freefall/Private/config.json" >/dev/null
open app/build/Freefall.app
```

### 4. 画面を送る前に短いテストをする

Mac で下のコードを実行すると、実際の接続処理を使って固定の短い文だけを送れます。マイクや画面は使いません。独自の relay.py がある場合は内容を先に確認してください。

```sh
.venv/bin/python - <<'PY'
import asyncio
from freefall.providers.private_ssh import LabProvider
from freefall.types import Message

async def check():
    question = Message("user", "接続できたら OK とだけ答えてください")
    async for part in LabProvider().stream([question], max_tokens=32):
        print(part, end="", flush=True)
    print()

asyncio.run(check())
PY
```

返答が届いたら、画面収録の許可と Settings → Privacy を確認し、機密情報のないメモを前面にして「フリー、画面見て」を試します。反応がない場合は SSH 接続、サーバーの起動、モデル名、下の通信仕様の順で切り分けます。

## 既存のサーバーを利用する場合

[標準リレー](src/freefall/providers/_lab_relay.py) は接続先の `127.0.0.1:8000/v1/chat/completions` に認証ヘッダーなしで POST します。`stream: true` と `chat_template_kwargs.enable_thinking: false` を受け付け、SSE の `choices[].delta.content` でテキストを返す必要があります。通常のチャットが動いても Freefall の操作命令の形式に従えるとは限りません。

ポート・認証・レスポンス形式が違う場合、config.json の host に URL を書くだけでは接続できません。必要なら標準リレーを参考に `Private/relay.py` を自作します。標準入力の JSON リクエストを読み、標準出力には文字列を JSON 化して 1 行ずつ返します。これは SSH 先で自分の権限で実行されるコードです。未確認のスクリプトを置いたり、鍵やトークンを埋め込んだりしないでください。標準に戻すには自作ファイルを別名に移します。
