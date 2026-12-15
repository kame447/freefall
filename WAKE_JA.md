# Macの呼びかけとQwen接続

Voiceで「フリー」での呼び出しをオンにする。「フリー」「フリーフォール」「フリーホール」のいずれかを単独で発話し、返事の後に指示を話す。待ち受けは音の特徴だけをMacで照合する。録音は保存しない。Live中と手動録音中は待ち受けを止める。呼びかけは本人認証には使えない。

指示は手動録音と同じ sendAudio と endAudio を通る。タブ・DM・アプリ名をこの拡張で解釈しない。画面の共有対象、モード、操作の確認と中止はFreefall標準の設定に従う。緊急停止後は手動入力で再開する。

## このMacでの再ビルド

1. Python 3.13の仮想環境に `uv pip install -e '.[wake,dev]'` で依存関係を入れる。既存の音声認識用の重みは `~/Library/Application Support/Freefall/Models/Qwen3-ASR-1.7B-8bit` に置く。音響テンプレートを未作成の場合は `.venv/bin/python scripts/build_wake_bank.py` を実行する。旧版で登録した5回分の声の特徴があれば引き続き使う。
2. アプリの設定で Qwen (SSH) を選ぶ。モデル名は既存の `Private/config.json` の model に合わせる。host はSSHの接続先名。画像は send_images が true の場合だけ許可される。既存の非公開の `Private/relay.py` が接続先で認証し、標準入力のChat Completionsリクエストに対してテキスト断片を1行1個のJSON文字列で返す。秘密情報はリポジトリに入れない。
3. アプリの再ビルド時は本家のバンドルに従い、既存のバンドルIDと署名方式を維持する。Resources/Hai.aiff がない場合は応答音に切り替わる。Application Support内の brain.json で root と python がこの作業ツリーを指すことを確認する。

Qwen (SSH) の通常録音には既存のMac上のQwen3-ASRを使う。操作の判断にはSSH接続先のQwenを使う。通常のOpenAI互換のメッセージと画像を使い、Qwen固有の指定は推論出力をオフにするオプションのみ。Liveは本家のリアルタイム音声用の別設定を使う。新たな送信先の確認やmacOSの許可はアプリで行う。
