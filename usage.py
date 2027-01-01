"""使い方の記録とおすすめ（;）。via.py から使う。
残すのは「どの操作を何回したか」の数だけ。打った文・話した内容・会話やプロジェクトの名前は残さない。
1日1回まで、その数をClaudeに渡して、使い方のコツとviaの直し方の案を作ってもらう。"""
import json, os, re, subprocess, threading, time, uuid
from datetime import date, timedelta
from pathlib import Path

HERE = Path(__file__).resolve().parent
KEEP = 30      # 数を残す日数
ENOUGH = 300   # 前にまとめてから、これだけ操作がたまったら自分でまとめる
LEAST = 50     # 自分で頼むときでも、これより少ないと案を作れない
OPEN = 6       # 見ていない案がこれだけあれば、新しくは作らない
# 画面から届いてよい名前。ここに合わないものは捨てる（文章や名前がまぎれ込まないように）
PLACES = "移動|読む|ボード|予約|サイト|コメント|メモ|設定|選ぶ窓|確認の窓|キー一覧|おすすめ"
NAME = re.compile(rf"(({PLACES}) (キー|効かないキー) ([!-~]|Enter|Escape|Tab|Space|Arrow(Up|Down|Left|Right))"
                  r"|マウス ([!-~]|会話を選ぶ)|(j|k)を続けて5回以上|声 (始めた|文字になった|聞こえない|聞き取れない|失敗|fが文字で入った))")
RULE = """あなたは、Claude Codeの会話をキーと声で動かす画面「via」の使われ方を見て、改善案を出す係です。
渡すのは、操作の回数・viaの説明・前に出した案です。次を守って、案を0〜3個出してください。
- 回数に根拠があるものだけ。why に、根拠の数字を入れる。根拠が弱ければ出さない（0個でよい）
- 回数だけでは理由が分からないときは、決めつけない
- 前に出した案と同じもの・似たものは出さない。「要らない」とされた案の方向も避ける
- viaの「考え方」に合うこと。機能を足すより、減らす・短くする案を先に考える
- kind は「コツ」（今ある機能をもっと楽に使う方法）か「直す」（viaの変更案）
- やさしい日本語で短く。title は25字くらい、why と how は1〜2文
答えはJSONだけ： {"ideas":[{"kind":"コツ","title":"","why":"","how":""}]}"""

lock = threading.RLock()
data = {"days": {}, "ideas": [], "made": 0, "since": 0}
state = {"busy": False, "error": ""}
file = None
tell = lambda: None  # 画面に知らせる。via.py が入れる
dirty = False


def load(folder, changed):
    global file, tell
    file, tell = folder / "usage.json", changed
    try:
        data.update(json.loads(file.read_text()))
    except (FileNotFoundError, ValueError):
        pass


def save():
    global dirty
    with lock:
        tmp = file.with_suffix(".tmp")
        with os.fdopen(os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w") as f:
            json.dump(data, f, ensure_ascii=False)
        tmp.replace(file)
        dirty = False


def add(name, n=1):
    global dirty
    with lock:
        today = data["days"].setdefault(date.today().isoformat(), {})
        today[name] = today.get(name, 0) + n
        data["since"] += n
        old = (date.today() - timedelta(days=KEEP)).isoformat()
        for d in [d for d in data["days"] if d < old]:
            del data["days"][d]
        dirty = True


def from_screen(counts):
    for name, n in list(counts.items())[:200]:
        if NAME.fullmatch(name) and type(n) is int and 0 < n < 10000:
            add(name, n)


def moved(was, now, since):
    """会話の状態が変わったとき。返事を待たせた時間と、止まった回数を数える"""
    if now == "run" and was in ("ask", "wait", "fail"):
        m = (time.time() - since) / 60
        add("判断待ちに答えるまで " + ("1分以内" if m < 1 else "10分以内" if m < 10 else "1時間以内" if m < 60 else "1時間より長い"))
    elif now == "stop":
        add("作業を自分で止めた")
    elif now == "fail":
        add("作業が途中で止まった")


def sent(context):
    add("指示を送った")
    if (context or 0) >= 70:
        add("コンテキスト70%以上のまま送った")


def totals(days=14):
    first, out = (date.today() - timedelta(days=days)).isoformat(), {}
    with lock:
        for d, row in data["days"].items():
            if d > first:
                for k, n in row.items():
                    out[k] = out.get(k, 0) + n
    return dict(sorted(out.items(), key=lambda x: -x[1]))


def fresh():
    return sum(i["state"] == "new" for i in data["ideas"])


def view():
    with lock:
        return {"ideas": [i for i in data["ideas"] if i["state"] == "new"], "made": data["made"], "since": data["since"],
                "enough": ENOUGH, "counts": list(totals().items()), **state}


def close(id, how):
    if how not in ("done", "no"):
        raise ValueError("その選び方はありません")
    with lock:
        idea = next((i for i in data["ideas"] if i["id"] == id and i["state"] == "new"), None)
        if not idea:
            raise ValueError("その案は、もうありません")
        idea["state"] = how
        save()
    tell()
    return idea


def forget():
    """数を全部消す。案は残す"""
    with lock:
        data.update(days={}, since=0)
        save()
    tell()


def parse(text):
    got = json.loads(text[text.index("{"):text.rindex("}") + 1])["ideas"]
    out = []
    for i in got[:3]:
        row = {k: str(i[k]).strip()[:300] for k in ("kind", "title", "why", "how")}
        if row["kind"] in ("コツ", "直す") and row["title"]:
            out.append({"id": uuid.uuid4().hex[:8], **row, "at": time.time(), "state": "new"})
    return out


def make(claude, env):
    """Claudeに案を作ってもらう。道具は渡さないので、数を読んで答えるだけ"""
    with lock:
        if state["busy"]:
            return
        if sum(totals().values()) < LEAST:
            raise ValueError("まだ使った記録が少ないので、案を作れません。しばらく使ってからお試しください。")
        state.update(busy=True, error="")
        counted = data["since"]
        words = {"new": "まだ見ていない", "done": "取り入れた", "no": "要らない"}
        ask = ("# 操作の回数（この14日）\n" + "\n".join(f"{k}: {n}" for k, n in totals().items())
               + f"\n\n記録のある日数: {len(data['days'])}"
               + "\n\n# 前に出した案\n" + ("\n".join(f"- {i['title']}（{words[i['state']]}）" for i in data["ideas"][-40:]) or "なし")
               + "\n\n# viaの説明\n" + (HERE / "仕組み.md").read_text(encoding="utf-8"))
    tell()
    try:
        p = subprocess.run([claude, "-p", "--model", "sonnet", "--tools", "", "--setting-sources", "", "--strict-mcp-config",
                            "--disable-slash-commands", "--no-session-persistence", "--system-prompt", RULE],
                           input=ask, capture_output=True, text=True, encoding="utf-8", cwd=file.parent, env=env, timeout=240)
        if p.returncode:
            raise ValueError((p.stdout or p.stderr).strip()[-200:])
        new = parse(p.stdout)
        with lock:
            data["ideas"] = (data["ideas"] + new)[-100:]
            data["since"] = max(0, data["since"] - counted)
    except (OSError, ValueError, KeyError, TypeError, AttributeError, subprocess.SubprocessError) as e:
        print("おすすめを作れませんでした:", type(e).__name__, e, flush=True)
        state["error"] = "案を作れませんでした。時間をおいて、もう一度お試しください。"
    finally:
        with lock:
            data["made"], state["busy"] = time.time(), False  # 失敗しても、自動では次の日まで試さない
            save()
        tell()


def due(plan):
    used = max([w.get("used") or 0 for w in (plan.get("limits") or {}).values()] or [0])
    return (data["since"] >= ENOUGH and time.time() - data["made"] > 20 * 3600 and fresh() < OPEN
            and used < 70)  # プランの残りが少ないときは、本来の仕事に残しておく


def keep(claude, env, plan):
    while True:
        time.sleep(30)
        try:
            if dirty:
                save()
            if due(plan):
                make(claude, env)
        except (OSError, ValueError) as e:
            print("使い方の記録:", e, flush=True)
