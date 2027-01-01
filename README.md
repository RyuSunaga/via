# via — vi with ai agent

Claude Code を、Vim風のキーと声で動かす画面です。会話をいくつも同時に進めて、返事が要るものだけにすぐ飛べます。

*A keyboard- and voice-driven local UI for running several Claude Code sessions at once. The interface is in Japanese.*

- プロジェクト（フォルダ）ごとに会話をまとめる
- 状態が色で分かる：作業中は青、判断待ちは赤、完了は緑
- 完了と判断待ちを、パソコンの通知で知らせる
- 声の入力は、Ubuntuではパソコンの中のWhisperで文字にする（声を外に送らない）
- 画面の分割、検索、`/` と `@` の補完、CLAUDE.mdやメモリの編集

## 必要なもの

Claude Code（ログイン済み）、Google Chrome、Python 3.9以上。UbuntuとMac向けです。Macはまだ実機で試していません。

## 入れ方

```sh
git clone https://github.com/RyuSunaga/via.git ~/projects/via
cd ~/projects/via
python3 via.py install   # アプリ一覧とデスクトップにボタンを作る
sh voice-ubuntu.sh       # 声の入力（Ubuntu 26.04以降。約600MB、なくても動く）
```

ボタンか `python3 via.py` で開きます。

## よく使うキー

| キー | 動き |
|---|---|
| `j` `k` | 下 / 上の会話へ |
| `a` | 返事を待っている会話へ |
| `v` / `i` | 声で入力 / 手で入力（`jk` で戻る） |
| `n` / `p` / `o` | 新しい会話 / 以前の会話 / プロジェクトを開く |
| `w` `h` `l` `q` | 画面を分ける / 左へ / 右へ / 枠を消す |
| `?` | キー一覧 |

## 気をつけること

- Claude Code を **autoモード**で動かします。普通の作業は確認なしで進みます。
- 127.0.0.1 だけで動きます。ネットや家の中のほかの機器に公開しないでください。
- プロジェクトは `~/projects` と `~/work` の中のフォルダです（`via.py` の `ROOTS` で変えられます）。

考え方と仕組みは [仕組み.md](仕組み.md) にあります。Anthropicの公式のものではありません。
