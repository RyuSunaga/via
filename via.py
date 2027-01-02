#!/usr/bin/env python3
"""via（vi with ai agent）: Claude Code をキーボードと声で動かす、自分用の画面。
  via.py        窓を開く（裏で動いていなければ起動する）
  via.py start  窓を開かずに、裏で動かすだけ（予約があるとき、パソコンに入ると自動で使われる）
  via.py stop   裏で動いているものを止める
  via.py install  アプリ一覧とデスクトップにボタンを作る
"""
import base64, calendar, hashlib, html, http.client, io, json, mimetypes, os, plistlib, queue, re, secrets, shlex, shutil, signal, socket, socketserver, subprocess, sys, threading, time, unicodedata, urllib.request, uuid, wave
from datetime import datetime, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, quote, unquote, urlparse

import usage

HERE = Path(__file__).resolve().parent
HOME = Path.home()
ROOTS = [HOME / "projects", HOME / "work"]  # 新しいプロジェクトは先頭に作る。workは前からの分
DATA = Path(os.environ.get("VIA_DATA", HOME / ".local/share/via"))
PORT = int(os.environ.get("VIA_PORT", "47615"))
SITE_PORT = PORT + 1  # 横に出すサイトの入口。画面とは別にして、サイトからviaを操作できないようにする
MAC = sys.platform == "darwin"
# アイコンから開くと、ふだんの道具の場所が見えないことがあるので足しておく
PATHS = os.pathsep.join([f"{HOME}/.local/bin", "/opt/homebrew/bin", "/usr/local/bin",
                         os.environ.get("PATH", ""), "/usr/bin", "/bin"])
CLAUDE = os.environ.get("VIA_CLAUDE") or shutil.which("claude", path=PATHS) or str(HOME / ".local/bin/claude")
TOOLS = {"Bash": "コマンドを実行中", "Read": "ファイルを読んでいます", "Write": "ファイルを書いています",
         "Edit": "ファイルを直しています", "Glob": "ファイルを探しています", "Grep": "ファイルを探しています",
         "WebSearch": "Webで調べています", "WebFetch": "Webページを読んでいます", "Agent": "手分けして作業中",
         "Skill": "手順を読んでいます"}

lock = threading.RLock()
# viaが自分で受け持つ命令。Claude Codeに渡さず、command() で動かす
OWN = [{"name": "model", "about": "この会話のモデルを変える", "skill": False},
       {"name": "clear", "about": "コンテキストを消して、まっさらから始める（前の会話の記録は残る）", "skill": False}]
commands = OWN[:]  # / で始まる命令の一覧（補完用）。始めるときにClaude Codeから聞く
models = []  # 選べるモデル。{"name": 渡す名前, "id": 正式な名前, "about": 説明}。これもClaude Codeから聞く
plan = {}  # 契約プランと使った量。全部の会話で共通
agents, listeners = {}, []
viewing = []  # いま目の前に出ている会話（分割していれば複数）。窓が後ろにあるか閉じていれば空


def token():
    old = HOME / ".local/share/narabe"  # 前の名前（ならべ）のときの会話と合言葉を引き継ぐ
    if "VIA_DATA" not in os.environ and old.is_dir() and not DATA.exists():
        old.rename(DATA)
    DATA.mkdir(parents=True, exist_ok=True, mode=0o700)
    f = DATA / "token"
    if not f.exists():
        fd = os.open(f, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        os.write(fd, secrets.token_urlsafe(24).encode())
        os.close(fd)
    return f.read_text()


def clock(t):
    d = time.localtime(t)
    return f"{d.tm_hour}:{d.tm_min:02}"


def emit(ev):
    with lock:
        for q in listeners:
            q.put(ev)


def set_plan(**new):
    """{"name": "Claude Pro", "limits": {"five_hour": {"used": 14, "reset": 秒}, "seven_day": ...}}"""
    with lock:
        if all(plan.get(k) == v for k, v in new.items()):
            return
        plan.update(new)
        (DATA / "plan.json").write_text(json.dumps(plan, ensure_ascii=False))
        emit({"t": "plan", "plan": plan})


def desktop_notice(title, body):
    """パソコンの通知。MacとUbuntuで出し方が違う"""
    if MAC:
        cmd = ["osascript", "-e", "on run argv", "-e",
               "display notification (item 2 of argv) with title (item 1 of argv)", "-e", "end run", title, body]
    else:
        cmd = ["notify-send", "-a", "via", "-i", str(HERE / "icon.svg"), "--",
               title, body.replace("&", "&amp;").replace("<", "&lt;")]
    try:
        p = subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        threading.Thread(target=p.wait, daemon=True).start()
    except OSError:  # 通知の道具がなくても、ほかは動かす
        pass


def trash(f):
    """ゴミ箱に入れる。完全には消さない"""
    if not MAC and shutil.which("gio") and subprocess.run(["gio", "trash", str(f)], stderr=subprocess.DEVNULL).returncode == 0:
        return
    box = HOME / ".Trash" if MAC else DATA / "trash"
    box.mkdir(parents=True, exist_ok=True)
    shutil.move(str(f), str(box / f"via {time.strftime('%Y-%m-%d %H%M%S')} {f.name}"))


def open_window(url):
    chrome = next((c for c in ("google-chrome", "google-chrome-stable", "chromium") if shutil.which(c)), None)
    if MAC:
        cmds = [["open", "-na", "Google Chrome", "--args", f"--app={url}"], ["open", url]]
    else:
        cmds = [[chrome, f"--app={url}"] if chrome else ["xdg-open", url]]
    for cmd in cmds:
        p = subprocess.Popen(cmd, start_new_session=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        if not MAC or p.wait() == 0:
            return


def install():
    """アプリ一覧（Macは「アプリケーション」）とデスクトップに、開くためのボタンを作る"""
    if MAC:
        app = HOME / "Applications/via.app"
        (app / "Contents/MacOS").mkdir(parents=True, exist_ok=True)
        with open(app / "Contents/Info.plist", "wb") as f:
            plistlib.dump({"CFBundleName": "via", "CFBundleIdentifier": "local.via", "CFBundleVersion": "1",
                           "CFBundleExecutable": "via", "CFBundlePackageType": "APPL", "LSUIElement": True,
                           # 中身がシェルの台本だと、Apple SiliconでRosettaを入れるよう言われることがあるので、そのまま動くと伝える
                           "LSArchitecturePriority": ["arm64", "x86_64"]}, f)
        run = app / "Contents/MacOS/via"
        run.write_text(f"#!/bin/sh\nexec {shlex.quote(sys.executable)} {shlex.quote(str(HERE / 'via.py'))}\n")
        run.chmod(0o755)
        link = HOME / "Desktop/via.app"
        if link.parent.is_dir() and not link.exists() and not link.is_symlink():
            link.symlink_to(app)
        print("デスクトップと、ホームの「アプリケーション」に「via」を置きました")
        return
    try:  # ドックが、viaの窓をviaのアイコンにまとめるための名前（Chromeが窓に付けるもの。使っている人ごとに違う）
        who = json.loads((HOME / ".config/google-chrome/Local State").read_text())["profile"]["last_used"]
    except (OSError, ValueError, KeyError):
        who = "Default"
    text = (f"[Desktop Entry]\nType=Application\nName=via\nComment=Claudeの会話をプロジェクトごとに動かす\n"
            f'Exec="{sys.executable}" "{HERE / "via.py"}"\nIcon={HERE / "icon.svg"}\nTerminal=false\nCategories=Utility;\n'
            f"StartupWMClass=chrome-127.0.0.1__-{who.replace(' ', '_')}\n")
    desk = subprocess.run(["xdg-user-dir", "DESKTOP"], capture_output=True, text=True).stdout.strip() \
        if shutil.which("xdg-user-dir") else ""
    for d in (HOME / ".local/share/applications", Path(desk) if desk else None):
        if d and d != HOME:
            d.mkdir(parents=True, exist_ok=True)
            f = d / "via.desktop"
            f.write_text(text)
            f.chmod(0o755)
            if shutil.which("gio"):
                subprocess.run(["gio", "set", str(f), "metadata::trusted", "true"], stderr=subprocess.DEVNULL)
    print("アプリ一覧とデスクトップに「via」を置きました")


def clean_env():
    env = {k: v for k, v in os.environ.items()
           if k != "CLAUDECODE" and not k.startswith("ORCA_")
           and not (k.startswith("CLAUDE_CODE_") and k != "CLAUDE_CODE_OAUTH_TOKEN")}
    env["PATH"] = PATHS
    return env


def look_up():
    """始めるときに1回、プラン・使った量・いつものモデルをClaude Codeに聞く。文は送らないので枠は減らない"""
    p = subprocess.Popen([CLAUDE, "-p", "--input-format", "stream-json", "--output-format", "stream-json", "--verbose",
                          "--no-session-persistence"], cwd=HOME, env=clean_env(), text=True,
                         stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
    timer = threading.Timer(40, p.kill)
    timer.start()
    try:
        for name in ("initialize", "get_context_usage", "get_usage"):
            p.stdin.write(json.dumps({"type": "control_request", "request_id": name, "request": {"subtype": name}}) + "\n")
        p.stdin.flush()
        left = 3
        for line in p.stdout:
            d = json.loads(line)
            if d.get("type") != "control_response":
                continue
            r = d["response"]
            got, left = r.get("response") or {}, left - 1
            if got.get("commands"):
                commands[:] = OWN + [{"name": c["name"], "about": (c.get("description") or "").split("\n")[0][:120],
                                "skill": "builtin" not in c or "menuDescription" in c}
                               for c in got["commands"]
                               if c["name"][0] != "_" and c["name"] not in ("model", "clear") and not (c.get("description") or "").startswith("(removed)")]
                emit({"t": "commands", "commands": commands})
            if got.get("models"):
                models[:] = [{"name": m["value"], "id": m.get("resolvedModel") or m["value"],
                              "about": "いつものモデル" if m["value"] == "default" else m.get("displayName") or ""}
                             for m in got["models"]]
                emit({"t": "models", "models": models})
            if r.get("request_id") == "initialize" and (got.get("account") or {}).get("subscriptionType"):
                set_plan(name=got["account"]["subscriptionType"])
            elif r.get("request_id") == "get_context_usage" and got.get("maxTokens"):
                model = got.get("model") or ""
                set_plan(model=model, context=round(got["totalTokens"] / got["maxTokens"] * 100),
                         windows={**plan.get("windows", {}), model: got["maxTokens"]})
                fill_in()
            elif r.get("request_id") == "get_usage" and got.get("rate_limits"):
                limits = {}
                for k in ("five_hour", "seven_day"):
                    w = got["rate_limits"].get(k)
                    if w and w.get("utilization") is not None:
                        reset = w.get("resets_at")
                        limits[k] = {"used": round(w["utilization"]),
                                     "reset": datetime.fromisoformat(reset).timestamp() if reset else None}
                if limits:
                    set_plan(limits=limits)
            if not left:
                break
    except (OSError, ValueError) as e:
        print("プランを調べられませんでした:", e, flush=True)
    finally:
        timer.cancel()
        p.kill()
        p.wait()


def fill_in():
    """まだ分からない会話は、記録の最後の返事からモデルとコンテキストを出す"""
    with lock:
        for a in agents.values():
            f = sessions_dir(a.cwd) / f"{a.session}.jsonl"
            if a.context is not None or not a.session or not f.exists():
                continue
            model, used = last_use(f)
            size = plan.get("windows", {}).get(model)
            a.model = a.model or model
            if size:
                a.context = round(used / size * 100)
            a.changed()


def last_use(f, size=4_000_000):
    with open(f, "rb") as h:
        h.seek(max(0, f.stat().st_size - size))
        found = None, 0
        for line in h:
            if b'"usage"' not in line:
                continue
            try:
                d = json.loads(line)
            except ValueError:
                continue
            u = d.get("message", {}).get("usage") if d.get("type") == "assistant" and not d.get("isSidechain") else None
            if u and d["message"].get("model") != "<synthetic>":
                found = d["message"]["model"], sum(u.get(k) or 0 for k in (
                    "input_tokens", "cache_read_input_tokens", "cache_creation_input_tokens", "output_tokens"))
    return found


class Whisper:
    """声を文字にする係。このパソコンの中だけで動く。最初に使うとき起動し、15分使わなければ止める（800MBほど使うため）"""
    BASE = HOME / ".local/share/whisper"
    MODEL = BASE / "models/ggml-large-v3-turbo-q5_0.bin"

    def __init__(self):
        self.proc, self.url, self.last, self.lock = None, "", 0, threading.Lock()

    def kind(self):
        if self.program() and self.MODEL.exists():
            return "whisper"
        return "os" if MAC else ""

    def program(self):
        own = self.BASE / "root/usr/bin/whisper-server"
        return str(own) if own.exists() else shutil.which("whisper-server", path=PATHS)

    def start(self):
        with self.lock:
            self.last = time.time()
            if self.proc and self.proc.poll() is None:
                return
            with socket.socket() as s:  # 空いている番号を借りる
                s.bind(("127.0.0.1", 0))
                port = s.getsockname()[1]
            path = "/" + secrets.token_urlsafe(16)
            env, lib = clean_env(), next(iter((self.BASE / "root/usr/lib").glob("*-linux-gnu")), None)
            parts = lib / "ggml/backends0" if lib else None
            if lib:
                env["LD_LIBRARY_PATH"] = str(lib)
            self.proc = subprocess.Popen(
                [self.program(), "-m", str(self.MODEL), "--host", "127.0.0.1", "--port", str(port),
                 "--request-path", path, "-l", "ja", "-t", "4", "-nt"],
                cwd=parts if parts and parts.is_dir() else HOME, env=env,
                stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            self.url = f"http://127.0.0.1:{port}{path}/inference"
            for _ in range(150):
                if self.proc.poll() is not None:
                    raise ValueError("Whisperを起動できませんでした")
                try:
                    socket.create_connection(("127.0.0.1", port), 1).close()
                    break
                except OSError:
                    time.sleep(0.1)
            threading.Thread(target=self.rest, args=(self.proc,), daemon=True).start()
            self.ask(wav_silence(), 1)  # 1回目は準備で遅いので、話している間に済ませる

    def rest(self, proc):
        while proc.poll() is None:
            time.sleep(20)
            if time.time() - self.last > 900:
                proc.terminate()

    def stop(self):
        if self.proc and self.proc.poll() is None:
            self.proc.terminate()

    def ask(self, wav, seconds):
        f = DATA / "words.txt"
        words = f.read_text().strip()[:400] if f.exists() else ""
        # 短い話は、見る範囲をせまくすると何倍も速い
        ctx = 0 if seconds > 22 else max(512, int(seconds * 60 + 64) // 64 * 64)
        edge = uuid.uuid4().hex
        body = b"".join(f'--{edge}\r\nContent-Disposition: form-data; name="{k}"\r\n\r\n{v}\r\n'.encode() for k, v in {
            "response_format": "json", "temperature": "0", "audio_ctx": ctx, "prompt": words.replace("\n", "、")}.items())
        body += (f'--{edge}\r\nContent-Disposition: form-data; name="file"; filename="a.wav"\r\n'
                 f"Content-Type: audio/wav\r\n\r\n").encode() + wav + f"\r\n--{edge}--\r\n".encode()
        req = urllib.request.Request(self.url, data=body, headers={"Content-Type": f"multipart/form-data; boundary={edge}"})
        d = json.loads(urllib.request.urlopen(req, timeout=180).read())
        if "error" in d:
            raise ValueError(str(d["error"])[:200])
        return "".join(x.strip() for x in d.get("text", "").split("\n"))

    def text(self, wav):
        self.start()
        with self.lock:
            self.last = time.time()
            return self.ask(wav, (len(wav) - 44) / 32000)


def wav_silence():
    out = io.BytesIO()
    with wave.open(out, "wb") as w:
        w.setparams((1, 2, 16000, 0, "NONE", ""))
        w.writeframes(bytes(32000))
    return out.getvalue()


whisper = Whisper()


def save():
    with lock:
        rows = [a.full() for a in agents.values()]
        tmp = DATA / "state.tmp"
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w") as f:
            json.dump(rows, f, ensure_ascii=False)
        tmp.replace(DATA / "state.json")


def order():
    """左の一覧で上に出すプロジェクトの名前。order.txt に1行に1つ、上から順に書く"""
    try:
        # Macは「プ」を「フ」と「゜」に分けて書くことがあるので、形をそろえて比べる
        return [unicodedata.normalize("NFC", s.strip()) for s in (DATA / "order.txt").read_text().splitlines() if s.strip()]
    except FileNotFoundError:
        return []


def pick(name):
    if "/" in name or name.startswith("."):
        raise ValueError("その名前は使えません")
    if not name:
        return HOME
    return next((r / name for r in ROOTS if (r / name).is_dir()), ROOTS[0] / name)


def sessions_dir(folder):
    return HOME / ".claude/projects" / re.sub(r"[^A-Za-z0-9]", "-", str(folder))


def said(d):
    """Claude Codeの記録1行から、人の目に見える言葉だけを取り出す"""
    if d.get("type") not in ("user", "assistant") or d.get("isMeta") or d.get("isSidechain"):
        return None
    c = d["message"]["content"]
    text = c if isinstance(c, str) else "\n".join(b.get("text", "") for b in c if b.get("type") == "text")
    text = text.strip()
    if not text or (d["type"] == "user" and text.startswith("<")):
        return None
    return {"who": "me" if d["type"] == "user" else "claude", "text": text}


def documents():
    """設定ページで開けるmdファイルの一覧。ここに出るもの以外は、読むことも書くこともできない"""
    out = [("全部に共通", "CLAUDE.md", HOME / ".claude/CLAUDE.md", ""), ("声の入力", "覚えさせる言葉", DATA / "words.txt", "")]
    folders = {}
    for r in reversed(ROOTS):
        if r.is_dir():
            folders.update({d.name: d for d in r.iterdir() if d.is_dir() and d.name[0] != "."})
    for name, d in [("home", HOME)] + sorted(folders.items()):
        out.append((name, "CLAUDE.md", d / "CLAUDE.md", ""))
        mem = sessions_dir(d) / "memory"
        index = (mem / "MEMORY.md").read_text() if (mem / "MEMORY.md").is_file() else ""
        names = {f: t for t, f in re.findall(r"\[([^\]]+)\]\(([^)]+\.md)\)", index)}
        for f in sorted(mem.glob("*.md"), key=lambda f: (f.name != "MEMORY.md", f.name)):
            out.append((name, "メモリの目次" if f.name == "MEMORY.md" else "メモリ：" + names.get(f.name, f.stem), f,
                        "" if f.name == "MEMORY.md" else "memory"))
    return [{"id": str(f), "group": g, "name": n, "path": str(f).replace(str(HOME), "~", 1), "exists": f.exists(),
             "kind": k} for g, n, f, k in out]


def document(id):
    row = next((d for d in documents() if d["id"] == id), None)
    if not row:
        raise ValueError("そのファイルは開けません")
    return Path(row["id"]), row


class Account:
    """Claudeのアカウント。ログインそのものはClaude Codeに任せ、ここでは合言葉やパスワードを持たない"""
    def __init__(self):
        self.proc, self.state, self.url = None, "", ""

    def run(self, *args):
        return subprocess.run([CLAUDE, "auth", *args], env=clean_env(), cwd=HOME, capture_output=True, text=True, timeout=30)

    def info(self):
        try:
            d = json.loads(self.run("status").stdout)
        except (OSError, ValueError, subprocess.TimeoutExpired):
            d = {}
        return {"in": bool(d.get("loggedIn")), "email": d.get("email"), "until": d.get("loginExpiresAt"),
                "state": self.state, "url": self.url}

    def idle(self):
        if any(a.asks or a.status == "run" for a in agents.values()):
            raise ValueError("作業中か判断待ちの会話があります。終わってから切り替えてください。")

    def tell(self, state, url=""):
        self.state, self.url = state, url
        emit({"t": "account"})

    def login(self):
        self.idle()
        self.cancel()
        self.proc = p = subprocess.Popen([CLAUDE, "auth", "login", "--claudeai"], env=clean_env(), cwd=HOME, text=True,
                                         stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        self.tell("wait")
        threading.Thread(target=self.follow, args=(p,), daemon=True).start()
        threading.Timer(600, p.kill).start()

    def follow(self, p):
        for line in p.stdout:
            m = re.search(r"https://\S+", line)
            if m and self.proc is p:
                self.tell("wait", m.group())
        ok = p.wait() == 0
        if self.proc is p:
            self.proc = None
            self.changed() if ok else None
            self.tell("done" if ok else "fail")

    def code(self, text):
        if self.proc and self.proc.poll() is None:
            self.proc.stdin.write(text.strip() + "\n")
            self.proc.stdin.flush()

    def cancel(self):
        p, self.proc = self.proc, None
        if p and p.poll() is None:
            p.terminate()
        self.tell("")

    def logout(self):
        self.idle()
        if self.run("logout").returncode:
            raise ValueError("ログアウトできませんでした")
        self.changed()
        self.tell("")

    def changed(self):
        """前のアカウントで動いているClaude Codeを止める。次に送るとき、新しいアカウントで続きから始まる"""
        with lock:
            for a in agents.values():
                a.close()
            plan.pop("limits", None)
            plan.pop("name", None)
            emit({"t": "plan", "plan": plan})
        threading.Thread(target=look_up, daemon=True).start()


account = Account()


# 質問を文章で書かれると選べないので、選択肢の出る道具で聞いてもらう
ASK_RULE = ("ユーザーに選んでもらう質問や、いくつかの質問への答えが必要なときは、文章で聞かずに AskUserQuestion ツールを使ってください。"
            "画面に選択肢が出て、番号で答えられます。聞かなくても決められることは、聞かずに進めてください。")
# 長い仕事の進み具合。Claudeが返事に書いた工程を読み取って、入力欄の上に出す（返事からは消す）
STEP_RULE = ("3つ以上の工程がある仕事や、エージェントに手分けする仕事では、始める前に、完成までの全部の工程を次の形で返事に書いてください。\n"
             "```工程\n✓ 終わった工程\n▶ 今の工程\n・ これからの工程\n```\n"
             "工程は3〜7個、1つ15字くらいで、ユーザーに分かる言葉にします。工程が進んだら、次の作業を始める前に、全部の工程を同じ形で書き直します。"
             "工程の名前は途中で変えません。全部終わったら、全部を ✓ にして書きます。"
             "これは画面が読み取って別の場所に出すので、同じ内容を表や文章でくり返さないでください。短い質問や、すぐ終わる仕事には書きません。\n"
             "エージェントを動かすときは、description を「係の名前：していること」の形の日本語にしてください（例：写真係：写真を切り出す）。")
STEPS = re.compile(r"```工程[^\n]*\n(.*?)(?:```|\Z)", re.S)
VIDEO, PICTURE = (".mp4", ".mov", ".m4v", ".webm"), (".png", ".jpg", ".jpeg", ".webp", ".gif")  # 横に出せる動画と画像
SKIP = {"node_modules", "__pycache__", "wp-local", "vendor", "dist", "venv"}


def find_files(agent, word, limit=8):
    """@ の補完。プロジェクトの中のファイルを名前で探す。隠しファイルは出さない"""
    tops = ROOTS if agent.folder == str(HOME) else [Path(agent.folder)]
    words, hits, count = unicodedata.normalize("NFKC", word).lower().split("/"), [], 0
    for top in tops:
        for here, dirs, files in os.walk(top):
            dirs[:] = sorted(d for d in dirs if d[0] != "." and d not in SKIP)
            for name in files + [d + "/" for d in dirs]:
                count += 1
                full = os.path.join(here, name)
                low = unicodedata.normalize("NFKC", os.path.relpath(full, top)).lower()
                if name[0] != "." and all(w in low for w in words):
                    last = name.lower().rstrip("/")
                    # 名前の頭が合うもの、浅い所にあるもの、新しいものを先に
                    hits.append((not last.startswith(words[-1]), words[-1] not in last, low.count("/"), full, name[-1] == "/"))
            if count > 30000:
                break
    return [os.path.relpath(h[3], agent.cwd) + ("/" if h[4] else "") for h in sorted(hits)[:limit]]


def stamp(f):
    return str(f.stat().st_mtime_ns) if f.exists() else ""


titles = {}


def past(folder):
    """そのプロジェクトで前にした会話。OrcaやターミナルのClaude Codeの分も含む"""
    used, out = {a.session for a in agents.values()}, []
    for f in sessions_dir(folder).glob("*.jsonl"):
        mtime = f.stat().st_mtime
        if f.stem in used:
            continue
        if titles.get(f, (0,))[0] != mtime:
            first = title = ""
            with open(f, "rb") as lines:
                for line in lines:
                    if b'-title"' in line[:80] or not first and b'"user"' in line:
                        try:
                            d = json.loads(line)
                        except ValueError:
                            continue
                        title = d.get("customTitle") or d.get("aiTitle") or title
                        e = said(d)
                        if e and e["who"] == "me":
                            first = first or e["text"].split("\n")[0][:60]
            titles[f] = (mtime, title or first)
        if titles[f][1]:
            out.append({"session": f.stem, "title": titles[f][1], "time": mtime})
    return sorted(out, key=lambda x: -x["time"])


def tail(f, size=8_000_000, count=60):
    """前の会話の終わりのほうだけを読む（記録は100MBを超えることがある）"""
    with open(f, "rb") as h:
        h.seek(max(0, f.stat().st_size - size))
        if h.tell():
            h.readline()
        out = []
        for line in h:
            try:
                e = said(json.loads(line))
            except ValueError:
                continue
            if e:
                out.append(e)
    return out[-count:]


def asks(text):
    """返事の終わりが、質問やお願いになっているか。終わりの2行だけを見る（途中の「？」は数えない）"""
    text = re.sub(r"```.*?(```|$)", "", text, flags=re.S)
    lines = [x.strip(" *_>-　") for x in text.strip().splitlines() if x.strip()]
    while lines and re.match(r"[1-9][.．)）:：]", lines[-1]) and not lines[-1].endswith(("？", "?")):
        lines.pop()  # 質問のあとに選択肢が並んでいるとき
    lines = lines[-2:]
    end = re.compile(r"[？?][」）)*_\s]*$|(教えて|選んで|決めて|お知らせ|お聞かせ|指示して|答えて)(ください|下さい|いただけ|もらえ)|"
                     r"(いい|よい|良い|よろしい)です(か|でしょうか)|どちらに(し|さ)")
    return any(end.search(x) for x in lines)


RESUME = "5時間の枠が戻りました。枠切れで止まる前の、指示の続きを進めてください。"  # 枠が戻ったとき、自動で送る言葉


class Agent:
    def __init__(self, name, folder, id=None, session=None, log=None, cwd=None, title=None,
                 status="idle", since=None, model=None, context=None,
                 used=None, stage=None, timer=None, want=None, resume=None, named=None, steps=None, **_):
        self.id, self.name, self.folder = id or uuid.uuid4().hex[:8], name, folder
        self.session, self.log, self.title = session, log or [], title
        self.named = named  # 題名を付けてから、何回返事が終わったか。まだ付けていなければ None
        self.doing, self.live, self.asks = "", "", []
        # 状態: idle まだ / run 作業中 / ask・wait・fail 判断待ち（wait は質問で終わった、fail は途中で止まった）/ done・stop 完了（stop は自分で止めた）
        # rest は、5時間の枠切れで止まった。枠が戻る時刻（resume）に、自動で続きを始める
        # 前回、動いている最中に受付が止まった会話は「途中で止まった」にする
        self.status = "fail" if status in ("run", "ask") else "done" if status == "idle" and self.log else status
        self.resume, self.hit = resume if status == "rest" else None, None  # hit は、この番で枠切れと言われたときの、戻る時刻
        if status == "rest" and not resume:
            self.status = "fail"
        self.since, self.shown, self.halted = since or time.time(), self.status, False
        # いま動いているもの。skills はこの番で使っているスキル、helpers は手分け中のClaude、tasks は裏で動くもの
        self.skills, self.helpers, self.tasks, self.parked = [], {}, {}, False
        # 工程。mark は done 済み / now 今 / todo これから。who はその工程で動いた係で、how は run 作業中 / done 終わった / stop 途中で止まった
        self.steps = steps or []
        self.crew()
        self.suggest = ""  # 次に言いそうなこと（Claude Codeが考えてくれる）
        self.used = used or []  # この会話で使ったスキル
        # ボードの段階: todo これから / doing 進行中 / reply 返事待ち / check 確認 / closed 済み。済みにするのは人だけで、ほかは自分で移る
        # review は、返事待ちと確認が1つの列だったときの名前
        self.stage = self.lane() if status in ("run", "ask") or stage == "review" or not stage and self.log else stage or "todo"
        self.model, self.context = model, context  # 使っているモデルと、会話の記憶を何%使ったか
        self.want = want  # /model で選んだモデル。なければ、いつものモデル
        self.timer = timer  # 予約で始まった会話なら、その予約
        self.proc, self.stopping = None, False
        self.cwd = cwd or self.place()

    def lane(self):
        now = "ask" if self.asks else self.status
        return {"run": "doing", "rest": "doing", "ask": "reply", "wait": "reply", "fail": "reply"}.get(now, "check")

    def place(self):
        """Claudeを動かす場所。メモリは場所ごとに分かれるので、専用のメモリがあるフォルダはそこで、
        なければいつものホームで動かす（そのフォルダのCLAUDE.mdは、始めるときに渡す）。会話の続きを開けるよう、最初に決めたら変えない。"""
        mem = sessions_dir(self.folder) / "memory"
        own = mem.is_dir() and any(mem.iterdir())
        return self.folder if own else str(HOME)

    def head(self):
        return {"id": self.id, "name": self.name, "folder": self.folder,
                "project": "" if self.folder == str(HOME) else Path(self.folder).name, "session": self.session, "cwd": self.cwd, "title": self.title,
                "model": self.model, "want": self.want, "context": self.context, "work": self.work(), "used": self.used, "suggest": self.suggest, "stage": self.stage, "timer": self.timer,
                "status": "ask" if self.asks else self.status, "since": self.since, "doing": self.doing, "resume": self.resume, "steps": self.steps,
                "ask": self.asks[0] if self.asks else None}

    def work(self):
        mine = {t.get("tool") for t in self.tasks.values()}
        return [{"kind": "スキル", "name": s} for s in self.skills] + \
               [h for k, h in self.helpers.items() if k not in mine] + list(self.tasks.values())

    def plan_steps(self, text):
        """返事の中の工程を読み取り、それを除いた返事を返す。前に動いた係は、同じ名前の工程に残す"""
        found = STEPS.findall(text)
        if not found:
            return text
        old, new = {s["name"]: s["who"] for s in self.steps}, []
        for row in found[-1].splitlines():
            m = re.match(r"\s*([✓✔▶►・])\ufe0e?\ufe0f?\s*(.+)", row)
            if m:
                name = m[2].strip()[:60]
                new.append({"name": name, "mark": "done" if m[1] in "✓✔" else "todo" if m[1] == "・" else "now", "who": old.pop(name, [])})
        if new:
            left = [w for who in old.values() for w in who]  # 名前の変わった工程の係も、消さずに今の工程へ
            at = next((s for s in new if s["mark"] == "now"), new[-1])
            at["who"] = left + at["who"]
            self.steps = new[:12]
            self.changed()
            save()
        return STEPS.sub("", text).strip()

    def join(self, id, text):
        """動き始めた係を、今の工程に入れる"""
        at = next((s for s in self.steps if s["mark"] == "now"), None)
        if at:
            name, _, job = text.replace(":", "：", 1).partition("：")
            at["who"].append({"id": id, "full": text, "name": name.strip() if job else "係", "job": (job or name).strip(),
                              "since": time.time(), "end": None, "how": "run"})

    def crew(self):
        """工程の係が、まだ動いているかを確かめる"""
        tools, names = {t.get("tool") for t in self.tasks.values()}, {t["name"] for t in self.tasks.values() if not t.get("tool")}
        for w in (w for s in self.steps for w in s["who"]):
            if w["id"] in self.helpers or w["id"] in tools or w["full"] in names and w["how"] == "run":
                w["how"], w["end"] = "run", None
                w["now"] = next((t.get("now", "") for t in self.tasks.values() if t.get("tool") == w["id"]), self.helpers.get(w["id"], {}).get("now", ""))
            elif w["how"] == "run":
                w["how"], w["end"], w["now"] = "done" if self.status == "run" and not self.halted else "stop", time.time(), ""

    def skill(self, name):
        if name and name not in self.skills:
            self.skills.append(name)
        if name and name not in self.used:
            self.used = (self.used + [name])[-30:]

    def rest_work(self):
        """手分けが終わったのにClaudeが話し始めないとき、作業中のまま残らないようにする"""
        with lock:
            if self.parked and self.status == "run" and not self.busy():
                self.parked, self.skills, self.status, self.doing = False, [], "done", ""
                self.changed()

    def busy(self):
        return any(t["kind"] == "手分け" for t in self.tasks.values())

    def full(self):
        return {**self.head(), "log": self.log, "live": self.live, "named": self.named}

    def changed(self):
        self.crew()
        now = "ask" if self.asks else self.status
        if now != self.shown:
            usage.moved(self.shown, now, self.since)
            self.shown, self.since = now, time.time()
            self.stage = self.lane()
            save()
            self.notify(now)
        emit({"t": "head", "agent": self.head()})

    def notify(self, now):
        """窓を閉じていても届くように、通知は画面ではなくここから出す"""
        word = {"done": "完了", "ask": "判断待ち", "wait": "判断待ち", "fail": "判断待ち（途中で止まりました）",
                "rest": f"枠切れ（{clock(self.resume)}に自動で続けます）"}.get(now)
        if not word or self.id in viewing:
            return
        first = next((e["text"] for e in self.log if e["who"] == "me"), "")
        title = (self.title or first.split("\n")[0])[:40]
        where = "home" if self.folder == str(HOME) else Path(self.folder).name
        desktop_notice(f"{word}：{where}", title)

    def add(self, who, text):
        entry = {"who": who, "text": text}
        self.log = (self.log + [entry])[-400:]
        emit({"t": "log", "id": self.id, "entry": entry})
        save()

    def start(self):
        cmd = [CLAUDE, "-p", "--input-format", "stream-json", "--output-format", "stream-json", "--verbose",
               "--include-partial-messages", "--permission-prompt-tool", "stdio", "--permission-mode", "auto", "--prompt-suggestions", "true"]
        extra = ASK_RULE + "\n\n" + STEP_RULE + ("\n\n" + TIMER_RULE if self.timer else "")
        if self.cwd != self.folder:
            extra += f"\n\nこの仕事の作業フォルダは {self.folder} です。指定がなければここで作業してください。"
            rules = Path(self.folder) / "CLAUDE.md"
            if rules.is_file():
                extra += f"\n\nこのフォルダの決まり（{rules}）:\n" + rules.read_text()[:60000]
        cmd += ["--append-system-prompt", extra]
        if self.session:
            cmd += ["--resume", self.session]
        if self.want:
            cmd += ["--model", self.want]
        env = clean_env()
        err = open(DATA / f"{self.id}.err", "w+")
        self.stopping = False
        self.skills, self.helpers, self.tasks, self.parked = [], {}, {}, False
        self.proc = subprocess.Popen(cmd, cwd=self.cwd, env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                     stderr=err, text=True, encoding="utf-8", bufsize=1)
        threading.Thread(target=self.read, args=(self.proc, err), daemon=True).start()
        self.ask_claude("plan", "initialize")

    def write(self, obj):
        self.proc.stdin.write(json.dumps(obj, ensure_ascii=False) + "\n")
        self.proc.stdin.flush()

    def ask_claude(self, name, subtype, **more):
        """Claude Code自身に情報を聞く（会話の量は増えない）。答えは handle の control_response に届く"""
        self.write({"type": "control_request", "request_id": f"{name}-{uuid.uuid4().hex}",
                    "request": {"subtype": subtype, **more}})

    def name_it(self):
        """話の中身に合った題名を、Claude Codeに付けてもらう。軽いモデルが短い抜き書きだけを読むので、会話の記憶は増えない。
        最初の返事のあとと、そのあと返事3回ごと。予約の会話は、毎回同じ名前で見分けるので付けない"""
        if self.timer:
            return
        self.named = None if self.named is None else self.named + 1
        mine = [e["text"][:300] for e in self.log if e["who"] == "me" and e["text"] != RESUME]
        if not mine or self.named is not None and self.named < 3:
            return
        last = next((e["text"][:300] for e in reversed(self.log) if e["who"] == "claude"), "")
        # persist を True にすると、前に付けた題名がそのまま返り、話題が変わっても直らない
        self.ask_claude("title", "generate_session_title", persist=False,
                        description="\n\n".join(["日本語の題名にする。", *mine[-3:], last]))

    def command(self, text):
        """viaが受け持つ命令（/model・/clear）なら動かして、画面に出す言葉を返す。ほかの文なら None"""
        m = re.fullmatch(r"[/／](model|clear|reset|new)(?:\s+(.*))?", text.strip(), re.I | re.S)
        if not m:
            return None
        with lock:
            return self.set_model((m[2] or "").strip()) if m[1].lower() == "model" else self.clear()

    def set_model(self, name):
        if not models:
            raise ValueError("モデルの一覧をまだ読めていません。少し待ってから、もう一度送ってください")
        key = re.sub(r"[\s-]+", " ", unicodedata.normalize("NFKC", name)).lower()
        hit = next((m for m in models if key in [re.sub(r"[\s-]+", " ", m[k]).lower() for k in ("name", "id", "about")]), None)
        if not hit:
            raise ValueError(f"「{name}」というモデルはありません" if name else "モデルの名前も書いてください（例：/model sonnet）")
        if self.proc and self.proc.poll() is None:
            self.ask_claude("model", "set_model", model=hit["name"])
            self.ask_claude("context", "get_context_usage")
        self.want = None if hit["name"] == "default" else hit["name"]
        if hit["id"] != self.model:
            self.model, self.context = hit["id"], None  # 入る量がモデルで違うので、％は数え直す
        self.changed()
        save()
        fill_in()
        return "モデルを変えました"

    def clear(self):
        """会話の記憶（コンテキスト）を空にする。前の会話の記録は消さず、「以前の会話」から開ける"""
        if self.asks or self.status == "run":
            raise ValueError("作業中・判断待ちの間は消せません。c で止めてから、もう一度送ってください")
        self.close()
        self.proc, self.session, self.log, self.title, self.context = None, None, [], None, None
        self.named = None
        self.doing, self.live, self.suggest, self.used, self.steps = "", "", "", [], []
        self.skills, self.helpers, self.tasks, self.parked = [], {}, {}, False
        self.status, self.resume = "idle", None
        self.shown = "idle"
        self.since, self.stage = time.time(), "todo"
        if not self.want:
            self.model = None
        emit({"t": "clear", "agent": self.head()})
        save()
        return "コンテキストを消しました。前の会話は " + (
            "p から開けます" if self.cwd == self.folder else "o の home から開けます")  # 記録は、動かした場所に残る

    def send(self, text, images):
        with lock:
            if not self.proc or self.proc.poll() is not None:
                self.start()
            content = [{"type": "image", "source": {"type": "base64", "media_type": i["type"], "data": i["data"]}}
                       for i in images]
            if text:
                content.append({"type": "text", "text": text})
            self.write({"type": "user", "message": {"role": "user", "content": content}})
            self.status, self.doing, self.halted, self.suggest = "run", "考えています", False, ""
            self.resume = self.hit = None
            if all(s["mark"] == "done" for s in self.steps):  # 全部終わった工程は、次の指示でしまう
                self.steps = []
            m = re.match(r"/(\S+)", text)
            if m and any(c["name"] == m.group(1) and c["skill"] for c in commands):
                self.skill(m.group(1))
            self.add("me", text + (f"\n（画像 {len(images)}枚）" if images else ""))
            self.changed()

    def answer(self, rid, body):
        with lock:
            ask = next((a for a in self.asks if a["id"] == rid), None)
            if not ask:
                return
            if body.get("allow"):
                inp = dict(ask["input"])
                if body.get("answers"):
                    inp["answers"] = body["answers"]
                res = {"behavior": "allow", "updatedInput": inp}
            else:
                res = {"behavior": "deny", "message": body.get("message") or "ユーザーが断りました。"}
            self.write({"type": "control_response",
                        "response": {"subtype": "success", "request_id": rid, "response": res}})
            self.asks.remove(ask)
            self.status, self.doing = "run", "考えています"
            self.add("me", body.get("label", ""))
            self.changed()

    def rest(self, text):
        """5時間の枠切れで止まったのなら、枠が戻る時刻に続きを始めるようにする。1週間の枠は何日も先なので、自動では続けない"""
        at = self.hit
        if not at and re.search(r"hit your (5-hour|session) limit", text, re.I):
            at = ((plan.get("limits") or {}).get("five_hour") or {}).get("reset")
        if not at or at <= time.time():  # 戻ったはずなのに止まったときは、くり返さない
            return False
        self.status, self.resume = "rest", at + 60
        self.add("err", f"5時間の枠を使い切りました。{clock(self.resume)}に自動で続けます（c でやめる。何か送れば、すぐ試します）。")
        return True

    def interrupt(self):
        with lock:
            if self.status == "rest":
                self.status, self.resume = "stop", None
                self.add("err", "自動で続けるのをやめました。")
                self.changed()
                return
            if self.proc and self.proc.poll() is None and (self.asks or self.status == "run"):
                self.halted = True
                self.write({"type": "control_request", "request_id": uuid.uuid4().hex,
                            "request": {"subtype": "interrupt"}})

    def close(self):
        self.stopping = True
        if self.proc and self.proc.poll() is None:
            self.proc.terminate()

    def read(self, proc, err):
        for line in proc.stdout:
            try:
                d = json.loads(line)
            except ValueError:
                continue
            with lock:
                if self.proc is not proc:  # /clear のあとに、前の会話の残りが届いても混ぜない
                    continue
                self.handle(d)
        proc.wait()
        err.seek(0)
        tail = err.read()[-600:].strip()
        err.close()
        with lock:
            if self.proc is not proc or self.stopping:
                return
            self.asks, self.live = [], ""
            self.skills, self.helpers, self.tasks, self.parked = [], {}, {}, False
            if self.status == "run":
                self.add("err", "Claudeが途中で止まりました。もう一度送ると続きから始めます。" + (f"\n{tail}" if tail else ""))
                self.status = "fail"
            self.doing = ""
            self.changed()

    def handle(self, d):
        t = d.get("type")
        if d.get("session_id") and d["session_id"] != self.session and not d.get("parent_tool_use_id"):
            self.session = d["session_id"]
            save()
        if t == "stream_event" and not d.get("parent_tool_use_id"):
            delta = d["event"].get("delta", {})
            if delta.get("type") == "text_delta":
                self.live += delta["text"]
                emit({"t": "live", "id": self.id, "text": delta["text"]})
        elif t == "control_response" and d["response"].get("subtype") == "success":
            name, got = d["response"].get("request_id", "").split("-")[0], d["response"].get("response") or {}
            if name == "plan" and (got.get("account") or {}).get("subscriptionType"):
                set_plan(name=got["account"]["subscriptionType"])
            elif name == "context" and got.get("maxTokens"):
                self.context = round(got["totalTokens"] / got["maxTokens"] * 100)
                self.model = got.get("model") or self.model
                if self.model:
                    set_plan(windows={**plan.get("windows", {}), self.model: got["maxTokens"]})
                self.changed()
                save()
            elif name == "title" and str(got.get("title") or "").strip():
                self.title, self.named = str(got["title"]).strip()[:60], 0
                self.changed()
                save()
        elif t == "control_response" and d["response"].get("request_id", "").startswith("model-"):
            self.want = None
            self.add("err", f"モデルを変えられませんでした：{d['response'].get('error') or ''}")
            self.ask_claude("context", "get_context_usage")
        elif t == "rate_limit_event":
            w = (d.get("rate_limit_info") or {}).get("unifiedWindows") or {}
            r = d.get("rate_limit_info") or {}
            self.hit = r.get("resetsAt") if r.get("status") == "rejected" and r.get("rateLimitType") == "five_hour" else None
            limits = {k: {"used": round(v["utilization"] * 100), "reset": v.get("resetsAt")}
                      for k, v in w.items() if v.get("utilization") is not None}
            if limits:
                set_plan(limits=limits)
        elif t == "assistant" and not d.get("parent_tool_use_id"):
            if d["message"].get("model") != "<synthetic>":  # 命令への返事は、モデルが書いたものではない
                self.model = d["message"].get("model") or self.model
            if self.status != "run":
                self.status = "run"
                self.changed()
            for b in d["message"]["content"]:
                if b["type"] == "text" and b["text"].strip():
                    self.live = ""
                    text = self.plan_steps(b["text"])
                    if text:
                        self.add("claude", text)
                elif b["type"] == "tool_use":
                    self.doing = TOOLS.get(b["name"], "作業中")
                    if b["name"] == "Skill":
                        self.skill(b["input"].get("skill", ""))
                    elif b["name"] in ("Agent", "Task"):
                        self.helpers[b["id"]] = {"kind": "手分け", "name": b["input"].get("description") or "作業",
                                                 "since": time.time()}
                        self.join(b["id"], self.helpers[b["id"]]["name"])
                    self.changed()
        elif t == "user" and not d.get("parent_tool_use_id") and isinstance(d["message"]["content"], list):
            ended = [self.helpers.pop(b.get("tool_use_id"), None) for b in d["message"]["content"]]
            if any(ended):
                self.changed()
        elif t == "prompt_suggestion":
            if self.status in ("done", "wait"):
                self.suggest = str(d.get("suggestion") or "")[:300]
                self.changed()
        elif t == "system" and d.get("subtype") == "background_tasks_changed":
            old = self.tasks
            self.tasks = {x["task_id"]: {**old.get(x["task_id"], {}),
                                         "kind": "手分け" if x.get("task_type") == "local_agent" else "裏で",
                                         "name": x.get("description") or "作業", "since": x["start_time"] / 1000}
                          for x in d.get("tasks", [])}
            if self.parked and not self.busy():
                threading.Timer(30, self.rest_work).start()
            self.changed()
        elif t == "system" and d.get("subtype") in ("task_started", "task_progress"):
            item = self.tasks.get(d.get("task_id")) or self.helpers.get(d.get("tool_use_id"))
            if item:
                item["tool"] = d.get("tool_use_id")
                if d["subtype"] == "task_progress":
                    item["now"] = TOOLS.get(d.get("last_tool_name"), "作業中")
                self.changed()
        elif t == "system" and d.get("subtype") == "task_notification":
            if d.get("status") in ("failed", "stopped", "killed"):
                for w in (w for s in self.steps for w in s["who"] if w["id"] == d.get("tool_use_id")):
                    w["how"], w["end"], w["now"] = "stop", time.time(), ""
                self.changed()
        elif t == "control_request" and d["request"].get("subtype") == "can_use_tool":
            r = d["request"]
            self.asks.append({"id": d["request_id"], "tool": r["tool_name"], "input": r.get("input", {}),
                              "why": r.get("description") or r.get("decision_reason") or ""})
            self.changed()
        elif t == "control_cancel_request":
            self.asks = [a for a in self.asks if a["id"] != d.get("request_id")]
            self.changed()
        elif t == "result":
            self.live, self.asks = "", []
            bad = d.get("is_error") or d.get("subtype") != "success"
            self.parked = False
            if self.busy() and not self.halted and not bad:  # 手分け中のClaudeを待っているだけで、まだ終わりではない
                self.parked, self.doing = True, "手分けした作業を待っています"
                self.changed()
                return
            self.skills, self.helpers = [], {}
            if self.halted:
                self.status = "stop"
                self.add("err", "止めました。")
            elif bad and self.rest(str(d.get("result") or "")):
                pass
            elif bad:
                self.status = "fail"
                self.add("err", str(d.get("result") or "途中で止まりました。"))
            else:
                last = next((e["text"] for e in reversed(self.log) if e["who"] != "err"), "")
                self.status = "wait" if self.log and self.log[-1]["who"] == "claude" and asks(last) else "done"
            self.halted, self.doing = False, ""
            try:
                self.ask_claude("context", "get_context_usage")
                if self.status in ("done", "wait"):
                    self.name_it()
            except OSError:  # もう終了していたら、前の値のまま
                pass
            self.changed()


# 予約: 決まった時刻に、新しい会話を自動で始める。時刻は「平日 9時」のような言葉で受け取る
timers = []  # {"id", "folder", "text", "spec", "when", "next", "on", "agent"}。agent は前の回の会話
TIMER_RULE = ("この会話は、予約した時刻に自動で始まりました。本人は見ていないことがあります。"
              "決められることは自分で決めて最後まで進め、終わりに結果を短くまとめてください。")
WEEK = "月火水木金土日"


def read_when(text, now=None):
    """「毎日 9時」「平日 8:30」「月・木 朝7時」「毎月1日 10時」「明日 15時」「3時間ごと」を読む。読めない言葉が残ったら断る"""
    now = now or datetime.now()
    s = unicodedata.normalize("NFKC", text)
    s = re.sub(r"\([^)]*\)", " ", s)
    s = re.sub(r"[\s、。,・]+", " ", s).strip()
    for a, b in (("正午", "12:00"), ("毎朝", "毎日 朝"), ("毎晩", "毎日 夜"), ("毎夜", "毎日 夜"), ("週末", "土日"), ("毎時間", "1時間ごと"), ("毎時", "1時間ごと")):
        s = s.replace(a, b)
    if not s:
        raise ValueError("いつ動かすかを書いてください")

    def take(pattern):
        nonlocal s
        m = re.search(pattern, s)
        if m:
            s = s[:m.start()] + " " + s[m.end():]
        return m

    def done(spec):
        left = re.sub(r"ごろ|頃|[ のにとは]", "", s)
        if left:
            raise ValueError(f"「{left}」が読み取れません")
        return spec

    m = take(r"(\d{1,2}) ?時間(ごと|おき|毎)")
    if m:
        if not 1 <= int(m[1]) <= 24:
            raise ValueError("1〜24時間ごとで書いてください")
        return done({"kind": "hours", "n": int(m[1])})
    times = set()
    while True:
        m = take(r"(午前|午後|朝|昼|夕方|夜)?の? ?(?<![\d/])(\d{1,2})(?::(\d{2})|時(?!間)(?:(半)|(\d{1,2})分)?)")
        if not m:
            break
        h, mi = int(m[2]), 30 if m[4] else int(m[3] or m[5] or 0)
        if m[1] == "夜" and h in (12, 24):
            raise ValueError("夜12時は「0時」と書いてください（日付が変わった後の時刻です）")
        if m[1] in ("午後", "夕方") and h < 12 or m[1] == "夜" and 5 <= h < 12 or m[1] == "昼" and h < 6:
            h += 12
        elif m[1] == "午前" and h == 12:
            h = 0
        if h > 23 or mi > 59:
            raise ValueError("時刻は 0:00〜23:59 で書いてください")
        times.add((h, mi))
    times = [list(t) for t in sorted(times)]
    if not times:
        raise ValueError("時刻も書いてください（例：平日 9時）")
    m = take(r"毎月 ?(?:(\d{1,2})日|末日?)")
    if m:
        if m[1] and not 1 <= int(m[1]) <= 31:
            raise ValueError("日にちは 1〜31 で書いてください")
        return done({"kind": "month", "day": int(m[1] or 31), "times": times})
    if take("毎日"):
        return done({"kind": "week", "days": list(range(7)), "times": times})
    if take("平日"):
        return done({"kind": "week", "days": list(range(5)), "times": times})
    day, moved = None, False
    m = take(r"(?:(\d{4})[年/] ?)?(\d{1,2})(?:/|月 ?)(\d{1,2})日?")
    if m:
        try:
            day = datetime(int(m[1] or now.year), int(m[2]), int(m[3]))
            moved = not m[1]
        except ValueError:
            raise ValueError("その日付はありません")
    else:
        for w, n in (("明後日|あさって", 2), ("明日|あした", 1), ("今日", 0)):
            if take(w):
                day = datetime(now.year, now.month, now.day) + timedelta(days=n)
                break
    if not day:
        m = take(rf"(?:毎週|毎)?の? ?((?:[{WEEK}](?:曜日?)?[ と]*)+)")
        if m:
            days = sorted({WEEK.index(c) for c in re.sub("曜日?", "", m[1]) if c in WEEK})
            return done({"kind": "week", "days": days, "times": times})
    done(None)
    if len(times) > 1:
        raise ValueError("1回だけの予約は、時刻を1つにしてください（くり返すなら「毎日」などを付けます）")
    at = (day or datetime(now.year, now.month, now.day)).replace(hour=times[0][0], minute=times[0][1])
    if at <= now and not day:
        at += timedelta(days=1)
    elif at <= now and moved:
        try:
            at = at.replace(year=at.year + 1)
        except ValueError:
            raise ValueError("その日付はありません")
    if at <= now:
        raise ValueError("その時刻は、もう過ぎています")
    return {"kind": "once", "at": at.isoformat()}


def say_when(spec):
    """読み取った結果を、決まった書き方にする（これをまた read_when で読める）"""
    if spec["kind"] == "hours":
        return f"{spec['n']}時間ごと"
    if spec["kind"] == "once":
        d = datetime.fromisoformat(spec["at"])
        year = f"{d.year}年" if d.year != datetime.now().year else ""
        return f"{year}{d.month}月{d.day}日({WEEK[d.weekday()]}) {d.hour}:{d.minute:02}"
    times = "・".join(f"{h}:{m:02}" for h, m in spec["times"])
    if spec["kind"] == "month":
        return ("毎月末 " if spec["day"] == 31 else f"毎月{spec['day']}日 ") + times
    days = spec["days"]
    return ("毎日 " if len(days) == 7 else "平日 " if days == list(range(5)) else "毎週 " + "・".join(WEEK[d] for d in days) + " ") + times


def next_time(spec, after=None):
    """after より後で、次に動かす時刻（秒）。もう無ければ None"""
    after = after or datetime.now()
    if spec["kind"] == "hours":
        return (after + timedelta(hours=spec["n"])).timestamp()
    if spec["kind"] == "once":
        at = datetime.fromisoformat(spec["at"])
        return at.timestamp() if at > after else None
    for n in range(63):
        d = datetime(after.year, after.month, after.day) + timedelta(days=n)
        if spec["kind"] == "week":
            hit = d.weekday() in spec["days"]
        else:  # 31日がない月は、月の最後の日に動かす
            hit = d.day == min(spec["day"], calendar.monthrange(d.year, d.month)[1])
        for h, m in spec["times"] if hit else []:
            if d.replace(hour=h, minute=m) > after:
                return d.replace(hour=h, minute=m).timestamp()
    return None


def save_timers():
    with lock:
        tmp = DATA / "timers.tmp"
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w") as f:
            json.dump(timers, f, ensure_ascii=False)
        tmp.replace(DATA / "timers.json")
        emit({"t": "timers", "timers": timers})


def set_timer(b):
    """予約を足す・直す"""
    text, name = str(b.get("text", "")).strip(), str(b.get("folder", "")).strip()
    if not text:
        raise ValueError("することを書いてください")
    if not pick(name).is_dir():
        raise ValueError("そのプロジェクトのフォルダが見つかりません")
    with lock:
        t = next((t for t in timers if t["id"] == b.get("id")), None)
        if b.get("id") and not t:
            raise ValueError("その予約は、もうありません")
        if not t or str(b["when"]).strip() != t["when"]:  # 時刻を変えていなければ、次の時刻もそのまま
            spec = read_when(str(b["when"]))
            new = {"spec": spec, "when": say_when(spec), "next": next_time(spec), "on": True}
        else:
            new = {}
        if not t:
            t = {"id": uuid.uuid4().hex[:8], "agent": None}
            timers.append(t)
        t.update(new, text=text, folder=name)
        save_timers()
    autostart()
    return {"id": t["id"]}


def fire(t, now=False):
    """予約を1回動かす。now は「今すぐ動かす」で、次の時刻は変えない"""
    with lock:
        if t not in timers or not now and not (t["on"] and t["next"] <= time.time()):
            return
        old = agents.get(t["agent"])
        if old and (old.asks or old.status in ("run", "rest")):  # 前の回が終わるまで待つ。重ねて動かさない
            if now:
                raise ValueError("前の回がまだ終わっていません")
            return
        folder, name = pick(t["folder"]), t["folder"] or "home"
        same = sum(a.folder == str(folder) for a in agents.values())
        a = Agent(name + (f" {same + 1}" if same else ""), str(folder), timer=t["id"])
        agents[a.id] = a
        t["agent"] = a.id
        if not now:  # 先に次の時刻を書いておく。途中で受付が止まっても、二重に動かさない
            t["next"] = next_time(t["spec"])
            if not t["next"]:
                timers.remove(t)
        save_timers()
        emit({"t": "add", "agent": a.full()})
        # 前の回が無事に終わっていて、そのあと話していなければ、一覧から外す（記録は残り、p で開ける）
        if old and old.status == "done" and old.id not in viewing and sum(e["who"] == "me" and e["text"] != RESUME for e in old.log) == 1:
            agents.pop(old.id)
            old.close()
            emit({"t": "del", "id": old.id})
        try:
            if not folder.is_dir():
                raise OSError(f"フォルダがありません（{folder}）")
            a.send(t["text"], [])
        except OSError as e:
            a.title = a.title or t["text"].split("\n")[0][:60]
            a.add("err", f"予約を動かせませんでした：{e}")
            a.status = "fail"
            a.changed()


def wake(a):
    """枠切れで止まった会話の続きを始める"""
    with lock:
        if agents.get(a.id) is not a or a.status != "rest" or a.resume > time.time():  # やめた・消した・もう自分で送った
            return
        try:
            a.send(RESUME, [])
        except OSError as e:
            a.status, a.resume = "fail", None
            a.add("err", f"自動で続けられませんでした：{e}")
            a.changed()


def online():
    """スリープから戻った直後など、まだネットにつながっていないときは待つ"""
    if any(os.environ.get(k) for k in ("HTTPS_PROXY", "https_proxy")):
        return True
    try:
        socket.create_connection(("api.anthropic.com", 443), 3).close()
        return True
    except OSError:
        return False


def shot_dirs():
    """パソコンのスクショが保存されるフォルダ"""
    if d := os.environ.get("VIA_SHOTS"):
        return [Path(d)]
    if MAC:
        r = subprocess.run(["defaults", "read", "com.apple.screencapture", "location"], capture_output=True, text=True).stdout.strip()
        return [Path(r).expanduser() if r else HOME / "Desktop"]
    pics = subprocess.run(["xdg-user-dir", "PICTURES"], capture_output=True, text=True).stdout.strip() if shutil.which("xdg-user-dir") else ""
    own = [Path(v).expanduser() for k in ("OMASNAP_SCREENSHOT_DIR", "OMARCHY_SCREENSHOT_DIR") if (v := os.environ.get(k))]  # Omarchyで変えた場所
    return list(dict.fromkeys(own + [Path(p) / n for p in (pics or HOME / "Pictures", HOME / "Pictures") for n in ("Screenshots", "スクリーンショット")]))


def shots():
    """スクショのファイル。新しいものから"""
    hits = []
    for d in shot_places:
        try:
            hits += [(f.stat().st_mtime, f) for f in d.iterdir() if f.suffix.lower() == ".png" and f.name[0] != "."
                     and (not MAC or re.match(r"Screen ?shot|スクリーンショット", unicodedata.normalize("NFC", f.name), re.I))]
        except OSError:
            pass
    return [f for _, f in sorted(hits, reverse=True)]


def image(f):
    return {"type": "image/png", "data": base64.b64encode(f.read_bytes()).decode()}


shot_places = []


def watch_shots():
    """スクショが撮られたら画面に知らせる。画面は、今の会話に付ける（送るのは本人が Enter を押したとき）"""
    try:
        shot_places[:] = shot_dirs()
    except OSError:
        return
    old = set(shots())
    while True:
        time.sleep(0.7)
        now = shots()
        for f in reversed(now):
            try:
                if f in old or time.time() - f.stat().st_mtime < 0.3:  # 書いている途中は待つ
                    continue
                old.add(f)
                if time.time() - f.stat().st_mtime < 60 and listeners:
                    emit({"t": "shot", "name": f.name})
            except OSError:
                pass


def tick():
    """時刻が来た予約と、枠が戻った会話を動かす。パソコンが切れていて過ぎた分は、何回分でも、ついたときに1回だけ"""
    while True:
        try:
            with lock:
                ready = [t for t in timers if t["on"] and t["next"] <= time.time()]
                rested = [a for a in agents.values() if a.status == "rest" and a.resume <= time.time()]
            if (ready or rested) and online():
                for a in rested:
                    wake(a)
                for t in ready:
                    fire(t)
        except Exception as e:  # 1つの予約の失敗で、ほかの予約まで止めない
            print("予約を動かせませんでした:", e, flush=True)
        time.sleep(5)


def autostart():
    """予約がある間だけ、パソコンに入ったとき受付が自分で始まるようにする（窓は開かない）"""
    if "VIA_DATA" in os.environ:
        return
    f = HOME / ("Library/LaunchAgents/local.via.plist" if MAC else ".config/autostart/via.desktop")
    me = str(HERE / "via.py")
    try:
        if not timers:
            f.unlink(missing_ok=True)
            return
        f.parent.mkdir(parents=True, exist_ok=True)
        if MAC:
            f.write_bytes(plistlib.dumps({"Label": "local.via", "ProgramArguments": [sys.executable, me, "start"],
                                          "RunAtLoad": True, "AbandonProcessGroup": True}))
        else:
            f.write_text(f'[Desktop Entry]\nType=Application\nName=via（予約を動かす）\nExec="{sys.executable}" "{me}" start\n'
                         f"Icon={HERE / 'icon.svg'}\nTerminal=false\nNoDisplay=true\n")
    except OSError as e:
        print("自動で始まる設定を書けませんでした:", e, flush=True)


class Server(ThreadingHTTPServer):
    def server_bind(self):
        """もとの動きは自分の名前をネットワークに聞く。Macだと何秒も待たされて起動に失敗することがあるので、聞かない"""
        socketserver.TCPServer.server_bind(self)
        self.server_name, self.server_port = self.server_address[:2]


class Web(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def reply(self, code, body=b"", kind="application/json"):
        if not isinstance(body, bytes):
            body = json.dumps(body, ensure_ascii=False).encode()
        self.send_response(code)
        self.send_header("Content-Type", kind + "; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("X-Frame-Options", "DENY")
        # Claudeの返事に変なものが混ざっても、画面から外へ通信させない
        self.send_header("Content-Security-Policy", "default-src 'none'; img-src data:; font-src 'self'; script-src 'unsafe-inline'; "
                         "style-src 'unsafe-inline'; connect-src 'self'; base-uri 'none'; form-action 'none'; "
                         f"frame-src http://*.localhost:{SITE_PORT}")
        self.end_headers()
        self.wfile.write(body)

    def ok(self):
        # ほかのサイトから勝手に操作されないように、合言葉とHostを確かめる
        q = parse_qs(urlparse(self.path).query).get("t", [""])[0]
        got = self.headers.get("X-Token") or (q if self.command == "GET" else "")
        good = self.headers.get("Host") == f"127.0.0.1:{PORT}" and secrets.compare_digest(got.encode(), TOKEN.encode())
        if not good:
            self.reply(403, {})
        return good

    def do_GET(self):
        if not self.ok():
            return
        path = urlparse(self.path).path
        if path == "/":
            icon = base64.b64encode((HERE / "icon.svg").read_bytes())
            self.reply(200, (HERE / "index.html").read_bytes().replace(b"ICON", icon, 1), "text/html")
        elif path in ("/fonts/jetbrains-mono.ttf", "/fonts/mplus1code.ttf"):
            self.reply(200, (HERE / path[1:]).read_bytes(), "font/ttf")
        elif path == "/folders":
            ROOTS[0].mkdir(exist_ok=True)
            self.reply(200, sorted({p.name for r in ROOTS if r.is_dir() for p in r.iterdir()
                                    if p.is_dir() and p.name[0] != "."}))
        elif path == "/files":
            q = parse_qs(urlparse(self.path).query)
            a = agents.get(q.get("id", [""])[0])
            self.reply(200, find_files(a, q.get("q", [""])[0]) if a else [])
        elif path == "/pages":
            a = agents.get(parse_qs(urlparse(self.path).query).get("id", [""])[0])
            self.reply(200, find_pages(a) if a else [])
        elif path == "/when":  # 書いた時刻を、どう読み取ったか
            try:
                spec = read_when(parse_qs(urlparse(self.path).query).get("q", [""])[0])
                self.reply(200, {"when": say_when(spec), "next": next_time(spec)})
            except ValueError as e:
                self.reply(400, {"error": str(e)})
        elif path == "/docs":
            self.reply(200, documents())
        elif path == "/account":
            self.reply(200, account.info())
        elif path == "/ideas":
            self.reply(200, usage.view())
        elif path == "/doc":
            try:
                f, row = document(parse_qs(urlparse(self.path).query).get("id", [""])[0])
                self.reply(200, {**row, "stamp": stamp(f), "text": f.read_text() if f.exists() else ""})
            except (OSError, ValueError) as e:
                self.reply(400, {"error": str(e)})
        elif path == "/pad":
            f = DATA / "memo.md"
            self.reply(200, {"stamp": stamp(f), "text": f.read_text() if f.exists() else ""})
        elif path == "/past":
            try:
                self.reply(200, past(pick(parse_qs(urlparse(self.path).query).get("folder", [""])[0])))
            except ValueError as e:
                self.reply(400, {"error": str(e)})
        elif path == "/events":
            self.events()
        else:
            self.reply(404, {})

    def events(self):
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.end_headers()
        q = queue.Queue()
        with lock:
            q.put({"t": "all", "page": f"{page()}.{START}",  # 受付が入れ替わったときも、画面を読み直させる
                    "plan": plan, "voice": whisper.kind(), "ideas": usage.fresh(), "order": order(),
                    "home": HERE.name if HERE.parent in ROOTS else "", "commands": commands, "models": models, "timers": timers, "agents": [a.full() for a in agents.values()]})
            listeners.append(q)
        try:
            while True:
                try:
                    msg = "data: " + json.dumps(q.get(timeout=20), ensure_ascii=False) + "\n\n"
                except queue.Empty:
                    msg = ": ping\n\n"
                self.wfile.write(msg.encode())
                self.wfile.flush()
        except OSError:
            pass
        finally:
            global viewing
            with lock:
                listeners.remove(q)
                if not listeners:
                    viewing = []

    def do_POST(self):
        if not self.ok():
            return
        try:
            if urlparse(self.path).path == "/voice":  # 声。文字にしたら捨てる（ファイルに残さない）
                size = int(self.headers.get("Content-Length", 0))
                if not 44 < size < 20_000_000:
                    raise ValueError("長さが合いません（10分まで）")
                self.reply(200, {"text": whisper.text(self.rfile.read(size))})
                return
            body = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0))) or b"{}")
            self.reply(200, self.act(urlparse(self.path).path, body) or {})
        except (KeyError, ValueError, OSError) as e:
            self.reply(400, {"error": str(e)})

    def act(self, path, b):
        global viewing
        if path == "/new":
            name, old = b.get("folder", "").strip(), {}
            folder = pick(name)
            folder.mkdir(exist_ok=True)
            if b.get("session"):
                row = next((x for x in past(folder) if x["session"] == b["session"]), None)
                if not row:
                    raise ValueError("その会話は見つかりません")
                old = {"session": row["session"], "title": row["title"], "cwd": str(folder),
                       "log": tail(sessions_dir(folder) / f"{row['session']}.jsonl")}
            elif b.get("title"):  # ボードに書いた「これから」。始めるまでは題名だけ
                old = {"title": str(b["title"]).strip()[:2000]}
            with lock:
                same = sum(a.folder == str(folder) for a in agents.values())
                a = Agent((name or "home") + (f" {same + 1}" if same else ""), str(folder), **old)
                agents[a.id] = a
                emit({"t": "add", "agent": a.full()})
                fill_in()
                save()
            return {"id": a.id}
        if path == "/view":
            viewing = b.get("ids") or []
            return
        if path == "/quit":
            threading.Thread(target=shutdown, daemon=True).start()
            return
        if path == "/voicewarm":
            whisper.start()
            return
        if path == "/voicelog":  # 声の入力がどこで止まったかを調べるため。話した内容は書かない
            f = DATA / "voice.log"
            with lock:
                old = f.read_text().splitlines()[-200:] if f.exists() else []
                f.write_text("\n".join(old + [time.strftime("%m-%d %H:%M:%S ") + str(b["step"])[:60]]) + "\n")
            return
        if path in ("/doc", "/doctrash"):
            with lock:
                f, row = document(b["id"])
                if stamp(f) != b["stamp"]:
                    raise ValueError("開いている間に、ほかで書き換えられました。今の文を控えてから、開き直してください。")
                if path == "/doc":
                    f.parent.mkdir(parents=True, exist_ok=True)
                    f.write_text(b["text"])
                    return {"stamp": stamp(f)}
                if row["kind"] != "memory":
                    raise ValueError("ここから消せるのはメモリだけです")
                trash(f)
                index = f.parent / "MEMORY.md"  # 目次からも、その行を外す
                if index.is_file():
                    index.write_text("".join(x for x in index.read_text().splitlines(True) if f"({f.name})" not in x))
            return
        if path == "/pad":  # メモ。ほかの窓で先に書き換わっていたら、上書きせずに今の中身を返す
            f, tmp = DATA / "memo.md", DATA / "memo.tmp"
            with lock:
                if stamp(f) != b["stamp"]:
                    return {"clash": True, "stamp": stamp(f), "text": f.read_text() if f.exists() else ""}
                fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
                with os.fdopen(fd, "w") as out:
                    out.write(str(b["text"]))
                tmp.replace(f)
                emit({"t": "pad", "stamp": stamp(f)})
                return {"stamp": stamp(f)}
        if path == "/account":
            {"login": account.login, "cancel": account.cancel, "logout": account.logout,
             "code": lambda: account.code(b["code"])}[b["do"]]()
            return
        if path == "/timer":
            return set_timer(b)
        if path == "/timerdo":
            with lock:
                t = next((t for t in timers if t["id"] == b["id"]), None)
                if not t:
                    raise ValueError("その予約は、もうありません")
                if b["do"] == "run":
                    fire(t, now=True)
                elif b["do"] == "del":
                    timers.remove(t)
                elif b["do"] == "off":
                    t["on"] = False
                elif b["do"] == "on":  # 止めていた間の分は動かさず、次の時刻から
                    after = next_time(t["spec"])
                    if not after:
                        raise ValueError("その時刻は、もう過ぎています。Enter で日時を直してください")
                    t.update(on=True, next=after)
                save_timers()
            autostart()
            return
        if path == "/usage":  # どの操作を何回したかの数だけ
            usage.from_screen(b["counts"])
            return
        if path == "/ideas":
            if b["do"] == "make":
                threading.Thread(target=usage.make, args=(CLAUDE, clean_env()), daemon=True).start()
            elif b["do"] == "forget":
                usage.forget()
            else:
                usage.close(b["id"], b["do"])
            return
        if path == "/shot":  # name ならその名前のスクショ、なければ一番新しいスクショ
            f = next((f for f in shots() if f.name == b.get("name", f.name)), None)
            if not f:
                raise ValueError("スクショが見つかりません。" + ("⌘⇧3（画面全体）か ⌘⇧4（選んだ所）で撮れます。撮ってもこう出るなら、システム設定でデスクトップを見る許可を出してください"
                                                                  if MAC else "PrtSc で撮れます" if shutil.which("omarchy") else "Shift+PrtSc（画面全体）か Alt+PrtSc（今の窓）で撮れます"))
            return image(f)
        if path == "/site":
            return open_site(b["target"])
        a = agents[b["id"]]
        if path == "/send":
            did = None if b.get("images") else a.command(b.get("text", ""))
            if did:
                return {"did": did}
            a.send(b.get("text", ""), b.get("images", []))
            usage.sent(a.context)
        elif path == "/answer":
            a.answer(b["ask"], b)
        elif path == "/stop":
            a.interrupt()
        elif path == "/stage":
            if b["stage"] not in ("todo", "doing", "reply", "check", "closed"):
                raise ValueError("その段階はありません")
            with lock:
                if b["stage"] == "closed" and a.status == "rest":  # 済みにしたら、自動では続けない
                    a.interrupt()
                a.stage = b["stage"]
                save()
                emit({"t": "head", "agent": a.head()})
        elif path == "/delete":
            a.close()
            if a.proc:
                try:
                    a.proc.wait(5)  # 動いたままだと、消したあとに記録が書き直される
                except subprocess.TimeoutExpired:
                    a.proc.kill()
                    a.proc.wait()
            if a.session:
                base = sessions_dir(a.cwd)
                for f in (base / f"{a.session}.jsonl", base / a.session):
                    if f.exists():
                        trash(f)
            with lock:
                agents.pop(a.id, None)
                emit({"t": "del", "id": a.id})
                save()
        elif path == "/close":
            with lock:
                agents.pop(a.id, None)
                a.close()
                emit({"t": "del", "id": a.id})
                save()


sites = {}  # 横に出しているサイト。名前（推測できない文字）→ 場所
site_server = None


def find_pages(agent, limit=300):
    """横に出せるHTML・動画・画像。新しく直したものから。画像は多いので、分けて数える"""
    hits, pics = [], []
    for top in ROOTS if agent.folder == str(HOME) else [Path(agent.folder)]:
        for here, dirs, files in os.walk(top):
            dirs[:] = [d for d in dirs if d[0] != "." and d not in SKIP - {"dist"}]
            for name in files:
                f = Path(here, name)
                end = f.suffix.lower()
                if name[0] != "." and end in (".html", ".htm", *VIDEO, *PICTURE) and f.is_file():
                    (pics if end in PICTURE else hits).append((f.stat().st_mtime, str(f), str(f.relative_to(top)), "picture" if end in PICTURE else "video" if end in VIDEO else "page"))
    return [{"target": t, "name": n, "time": m, "kind": k} for m, t, n, k in sorted(hits, reverse=True)[:limit] + sorted(pics, reverse=True)[:limit * 2]]


def open_site(target):
    """サイトを横に出す準備。target は、プロジェクトの中のHTML・動画・画像か、このパソコンで動いているサイトのURL"""
    if not site_server:
        raise ValueError(f"サイトを出す入口（{SITE_PORT}番）を、ほかのソフトが使っています")
    if re.match(r"https?://", target):
        u = urlparse(target)
        if u.scheme != "http" or u.hostname not in ("localhost", "127.0.0.1") or (u.port or 80) in (PORT, SITE_PORT):
            raise ValueError("出せるのは、このパソコンで動いているサイト（http://localhost:番号）だけです")
        site, at = {"host": u.hostname, "port": u.port or 80}, (u.path or "/") + (f"?{u.query}" if u.query else "")
        key = f"{u.hostname}:{u.port}"
    else:
        f = Path(target).resolve()
        top = next((r.resolve() / f.relative_to(r.resolve()).parts[0] for r in ROOTS
                    if f.is_relative_to(r.resolve()) and len(f.relative_to(r.resolve()).parts) > 1), None)
        if not top or not f.is_file() or f.suffix.lower() not in (".html", ".htm", *VIDEO, *PICTURE):
            raise ValueError("そのページは見つかりません")
        site, at = {"top": top, "base": f.parent, "seen": set()}, ("/__via/view/" if f.suffix.lower() in VIDEO + PICTURE else "/") + quote(str(f.relative_to(top)))
        key = str(f.parent)
    name = "s" + hashlib.sha256(f"{TOKEN} {key}".encode()).hexdigest()[:32]
    with lock:
        sites.setdefault(name, site)
    return {"origin": f"http://{name}.localhost:{SITE_PORT}", "path": at, "top": str(site.get("top", ""))}


class Site(BaseHTTPRequestHandler):
    """サイトをそのまま渡す係。HTMLにだけ、クリックした所を調べる部品（pick.js）を足す。元のファイルは変えない"""
    def log_message(self, *a):
        pass

    def give(self, code, body, kind, extra=()):
        if kind.startswith("text/html"):
            tag = (f'<script src="/__via/pick.js" data-home="http://127.0.0.1:{PORT}" data-since="{time.time_ns()}"></script>').encode()
            m = re.search(rb"</head\s*>", body, re.I)
            body = body[:m.start()] + tag + body[m.start():] if m else body + tag
        self.send_response(code)
        for k, v in [("Content-Type", kind), ("Content-Length", str(len(body))), ("Cache-Control", "no-store"), *extra]:
            self.send_header(k, v)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def handle_any(self):
        try:
            name, _, rest = (self.headers.get("Host") or "").partition(".")
            site = sites.get(name) if rest == f"localhost:{SITE_PORT}" else None
            path = unquote(urlparse(self.path).path)
            if not site:
                self.give(404, b"", "text/plain")
            elif path.startswith("/__via/view/") and "top" in site:
                self.view(path[12:])
            elif path == "/__via/pick.js":
                self.give(200, (HERE / "pick.js").read_bytes(), "text/javascript; charset=utf-8")
            elif path == "/__via/new":
                since = int(parse_qs(urlparse(self.path).query).get("since", ["0"])[0])
                self.give(200, json.dumps({"new": self.newer(site, since)}).encode(), "application/json")
            elif "top" in site:
                self.file(site, path)
            else:
                self.relay(site)
        except (OSError, ValueError, http.client.HTTPException):  # 途中で閉じられた、など
            self.close_connection = True

    do_GET = do_HEAD = do_POST = do_PUT = do_PATCH = do_DELETE = do_OPTIONS = handle_any

    def view(self, path):
        """動画か画像を1つだけ出すページ。コメントの付け方や動かし方は pick.js が受け持つ"""
        name, src = html.escape(path.rpartition("/")[2]), html.escape("/" + quote(path))
        tag = f'<video src="{src}" controls loop playsinline data-via></video>' if Path(path).suffix.lower() in VIDEO else f'<img src="{src}" alt="" data-via>'
        self.give(200, (f"<!doctype html><html><head><meta charset=utf-8><title>{name}</title><style>html,body{{margin:0;height:100%;background:#000;color:#ddd5c4;font:14px/1.7 sans-serif}}"
                        "body{display:flex;align-items:center;justify-content:center}video,img{max-width:100%;max-height:100vh;outline:0}</style></head>"
                        f"<body>{tag}</body></html>").encode(), "text/html; charset=utf-8")

    def newer(self, site, since):
        for f in list(site.get("seen", ())):
            try:
                quiet = 2_000_000_000 if f.suffix.lower() in VIDEO else 300_000_000  # 書いている途中は待つ。動画は書き出しに時間がかかる
                if since < f.stat().st_mtime_ns < time.time_ns() - quiet:
                    return True
            except OSError:
                pass
        return False

    def file(self, site, path):
        # / で始まる場所は、プロジェクトの一番上になければ、開いたHTMLのあるフォルダから探す
        for base in (site["top"], site["base"]):
            f = (base / path.lstrip("/")).resolve()
            if f.is_dir():
                if not path.endswith("/"):
                    self.give(302, b"", "text/plain", [("Location", quote("/" + path.strip("/")) + "/")])
                    return
                f = f / "index.html"
            # プロジェクトの外と、隠しファイル（.env や .git）は渡さない
            if f.is_file() and f.is_relative_to(site["top"]) and not any(x[0] == "." for x in f.relative_to(site["top"]).parts):
                site["seen"].add(f)
                kind = mimetypes.guess_type(f.name)[0] or "application/octet-stream"
                if f.suffix.lower() in VIDEO:
                    self.film(f, "video/webm" if f.suffix.lower() == ".webm" else "video/mp4")
                    return
                body = f.read_bytes()
                if kind.startswith("text/") and kind != "text/html" or kind == "application/javascript":
                    kind += "; charset=utf-8"
                self.give(200, body, kind)
                return
        self.give(404, "<meta charset=utf-8><p>ページが見つかりません".encode(), "text/html; charset=utf-8")

    def film(self, f, kind):
        """動画。好きな所へ飛べるように、頼まれた範囲だけを少しずつ渡す"""
        size = f.stat().st_size
        m = re.fullmatch(r"bytes=(\d*)-(\d*)", self.headers.get("Range") or "")
        a, b = 0, size - 1
        if m and (m[1] or m[2]):
            a, b = (int(m[1]), min(int(m[2] or b), b)) if m[1] else (max(size - int(m[2]), 0), b)
            if a > b:
                self.send_response(416)
                self.send_header("Content-Range", f"bytes */{size}")
                self.end_headers()
                return
        else:
            m = None
        self.send_response(206 if m else 200)
        for k, v in [("Content-Type", kind), ("Content-Length", str(b - a + 1)), ("Accept-Ranges", "bytes"), ("Cache-Control", "no-store"),
                     *([("Content-Range", f"bytes {a}-{b}/{size}")] if m else [])]:
            self.send_header(k, v)
        self.end_headers()
        if self.command == "HEAD":
            return
        with open(f, "rb") as src:
            src.seek(a)
            left = b - a + 1
            while left > 0 and (part := src.read(min(left, 262144))):
                self.wfile.write(part)
                left -= len(part)

    def relay(self, site):
        there, here = f"{site['host']}:{site['port']}", f"http://{self.headers['Host']}"
        skip = {"host", "connection", "accept-encoding", "content-length", "transfer-encoding", "upgrade",
                "if-none-match", "if-modified-since"}
        head = {k: v.replace(here, f"http://{there}") for k, v in self.headers.items() if k.lower() not in skip}
        size = int(self.headers.get("Content-Length") or 0)
        c = http.client.HTTPConnection(site["host"], site["port"], timeout=60)
        try:
            c.request(self.command, self.path, self.rfile.read(size) if size else None,
                      {**head, "Host": there, "Accept-Encoding": "identity"})
            r = c.getresponse()
        except OSError:
            self.give(502, f"<meta charset=utf-8><p>http://{there} が動いていません。動かしてから、開き直してください。".encode(),
                      "text/html; charset=utf-8")
            return
        # 枠の中に出すのを断る指定は外す（自分のサイトなので）
        drop = {"content-type", "content-length", "cache-control", "connection", "transfer-encoding", "keep-alive", "date", "server",
                "x-frame-options", "content-security-policy"}
        extra = [(k, v.replace(f"http://{there}", here) if k.lower() == "location" else v)
                 for k, v in r.getheaders() if k.lower() not in drop]
        kind = r.getheader("Content-Type") or "application/octet-stream"
        if kind.startswith("text/html") or self.command == "HEAD" or r.status in (204, 304):
            self.give(r.status, r.read(), kind, extra)
            return
        self.send_response(r.status)  # 大きいものや、少しずつ届くものは、届いた分から渡す
        for k, v in [("Content-Type", kind), ("Cache-Control", "no-store"), *extra]:
            self.send_header(k, v)
        self.end_headers()
        while part := r.read1(65536):
            self.wfile.write(part)
            self.wfile.flush()


def serve_sites():
    global site_server
    try:
        site_server = Server(("127.0.0.1", SITE_PORT), Site)
    except OSError as e:  # 使えなくても、会話のほうは動かす
        print("サイトを出す入口を開けません:", e, flush=True)
        return
    site_server.daemon_threads = True
    threading.Thread(target=site_server.serve_forever, daemon=True).start()


def shutdown(*_):
    save()
    usage.save()
    for a in list(agents.values()):
        a.close()
    whisper.stop()
    time.sleep(0.3)
    os._exit(0)


def page():
    return str((HERE / "index.html").stat().st_mtime_ns)


def watch():
    """自分のファイルが直されたら、自分で新しくなる。
    画面はすぐ知らせて読み直させる。受付は、作業中・判断待ちの会話と、裏で動いているものがなくなってから入れ替わる。"""
    me, seen, mine = Path(__file__), page(), Path(__file__).stat().st_mtime_ns
    while True:
        time.sleep(1)
        try:
            now = page()
            if now != seen and time.time() - int(now) / 1e9 > 1:
                seen = now
                emit({"t": "page", "page": now})
            m = me.stat().st_mtime_ns
            if m == mine or time.time() - m / 1e9 < 2:
                continue
            try:
                compile(me.read_text(), str(me), "exec")
            except SyntaxError as e:  # 書きかけや間違いなら、今の版で動き続ける
                print("新しい版に間違いがあるので入れ替えません:", e, flush=True)
                mine = m
                continue
            with lock:
                if any(a.asks or a.status == "run" or a.tasks for a in agents.values()):
                    continue
                save()
                usage.save()
                for a in agents.values():
                    a.close()
                whisper.stop()
                os.execv(sys.executable, [sys.executable, str(me), "serve"])
        except OSError:
            continue


def serve():
    srv = Server(("127.0.0.1", PORT), Web)
    srv.daemon_threads = True
    try:
        for row in json.loads((DATA / "state.json").read_text()):
            a = Agent(**row)
            agents[a.id] = a
    except FileNotFoundError:
        pass
    try:
        plan.update(json.loads((DATA / "plan.json").read_text()))
    except (FileNotFoundError, ValueError):
        pass
    try:
        timers[:] = json.loads((DATA / "timers.json").read_text())
    except FileNotFoundError:
        pass
    usage.load(DATA, lambda: emit({"t": "ideas", "n": usage.fresh()}))
    signal.signal(signal.SIGTERM, lambda *_: threading.Thread(target=shutdown).start())
    fill_in()
    serve_sites()
    threading.Thread(target=look_up, daemon=True).start()
    threading.Thread(target=watch, daemon=True).start()
    threading.Thread(target=usage.keep, args=(CLAUDE, clean_env(), plan), daemon=True).start()
    threading.Thread(target=tick, daemon=True).start()
    threading.Thread(target=watch_shots, daemon=True).start()
    srv.serve_forever()


def call(path, post=False):
    req = urllib.request.Request(f"http://127.0.0.1:{PORT}{path}", headers={"X-Token": TOKEN},
                                 data=b"{}" if post else None)
    return urllib.request.urlopen(req, timeout=2).read()


def alive():
    try:
        call("/folders")
        return True
    except OSError:
        return False


TOKEN = token()
START = time.time_ns()
if __name__ == "__main__":
    mode = sys.argv[1] if len(sys.argv) > 1 else "open"
    if mode == "serve":
        serve()
    elif mode == "install":
        install()
    elif mode == "stop":
        print("止めました" if alive() and call("/quit", True) is not None else "動いていません")
    else:
        if not alive():
            with open(DATA / "server.log", "a") as out:
                subprocess.Popen([sys.executable, __file__, "serve"], stdin=subprocess.DEVNULL, stdout=out,
                                 stderr=out, start_new_session=True)
            for _ in range(50):
                if alive():
                    break
                time.sleep(0.1)
            else:
                sys.exit(f"起動できませんでした。{DATA}/server.log を見てください")
        url = f"http://127.0.0.1:{PORT}/?t={TOKEN}"
        if mode != "start":
            open_window(url)
