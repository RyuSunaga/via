#!/usr/bin/env python3
"""via（vi with ai agent）: Claude Code をキーボードと声で動かす、自分用の画面。
  via.py        窓を開く（裏で動いていなければ起動する）
  via.py stop   裏で動いているものを止める
  via.py install  アプリ一覧とデスクトップにボタンを作る
"""
import base64, io, json, os, plistlib, queue, re, secrets, shlex, shutil, signal, socket, subprocess, sys, threading, time, unicodedata, urllib.request, uuid, wave
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

HERE = Path(__file__).resolve().parent
HOME = Path.home()
ROOTS = [HOME / "projects", HOME / "work"]  # 新しいプロジェクトは先頭に作る。workは前からの分
DATA = Path(os.environ.get("VIA_DATA", HOME / ".local/share/via"))
PORT = int(os.environ.get("VIA_PORT", "47615"))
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
commands = []  # / で始まる命令の一覧（補完用）。始めるときにClaude Codeから聞く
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
                           "CFBundleExecutable": "via", "CFBundlePackageType": "APPL", "LSUIElement": True}, f)
        run = app / "Contents/MacOS/via"
        run.write_text(f"#!/bin/sh\nexec {shlex.quote(sys.executable)} {shlex.quote(str(HERE / 'via.py'))}\n")
        run.chmod(0o755)
        link = HOME / "Desktop/via.app"
        if link.parent.is_dir() and not link.exists() and not link.is_symlink():
            link.symlink_to(app)
        print("デスクトップと、ホームの「アプリケーション」に「via」を置きました")
        return
    text = (f"[Desktop Entry]\nType=Application\nName=via\nComment=Claudeの会話をプロジェクトごとに動かす\n"
            f'Exec="{sys.executable}" "{HERE / "via.py"}"\nIcon={HERE / "icon.svg"}\nTerminal=false\nCategories=Utility;\n')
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
                commands[:] = [{"name": c["name"], "about": (c.get("description") or "").split("\n")[0][:120],
                                "skill": "builtin" not in c or "menuDescription" in c}
                               for c in got["commands"]
                               if c["name"][0] != "_" and not (c.get("description") or "").startswith("(removed)")]
                emit({"t": "commands", "commands": commands})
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
    for name, d in [("なんでも", HOME)] + sorted(folders.items()):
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


class Agent:
    def __init__(self, name, folder, id=None, session=None, log=None, cwd=None, title=None,
                 status="idle", since=None, model=None, context=None,
                 used=None, **_):
        self.id, self.name, self.folder = id or uuid.uuid4().hex[:8], name, folder
        self.session, self.log, self.title = session, log or [], title
        self.doing, self.live, self.asks = "", "", []
        # 状態: idle まだ / run 作業中 / ask・wait・fail 判断待ち（wait は質問で終わった、fail は途中で止まった）/ done・stop 完了（stop は自分で止めた）
        # 前回、動いている最中に受付が止まった会話は「途中で止まった」にする
        self.status = "fail" if status in ("run", "ask") else "done" if status == "idle" and self.log else status
        self.since, self.shown, self.halted = since or time.time(), self.status, False
        # いま動いているもの。skills はこの番で使っているスキル、helpers は手分け中のClaude、tasks は裏で動くもの
        self.skills, self.helpers, self.tasks, self.parked = [], {}, {}, False
        self.suggest = ""  # 次に言いそうなこと（Claude Codeが考えてくれる）
        self.used = used or []  # この会話で使ったスキル
        self.model, self.context = model, context  # 使っているモデルと、会話の記憶を何%使ったか
        self.proc, self.stopping = None, False
        self.cwd = cwd or self.place()

    def place(self):
        """Claudeを動かす場所。メモリは場所ごとに分かれるので、専用のメモリがあるフォルダはそこで、
        なければいつものホームで動かす（そのフォルダのCLAUDE.mdは、始めるときに渡す）。会話の続きを開けるよう、最初に決めたら変えない。"""
        mem = sessions_dir(self.folder) / "memory"
        own = mem.is_dir() and any(mem.iterdir())
        return self.folder if own else str(HOME)

    def head(self):
        return {"id": self.id, "name": self.name, "folder": self.folder,
                "project": "" if self.folder == str(HOME) else Path(self.folder).name, "session": self.session, "cwd": self.cwd, "title": self.title,
                "model": self.model, "context": self.context, "work": self.work(), "used": self.used, "suggest": self.suggest,
                "status": "ask" if self.asks else self.status, "since": self.since, "doing": self.doing,
                "ask": self.asks[0] if self.asks else None}

    def work(self):
        mine = {t.get("tool") for t in self.tasks.values()}
        return [{"kind": "スキル", "name": s} for s in self.skills] + \
               [h for k, h in self.helpers.items() if k not in mine] + list(self.tasks.values())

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
        return {**self.head(), "log": self.log, "live": self.live}

    def changed(self):
        now = "ask" if self.asks else self.status
        if now != self.shown:
            self.shown, self.since = now, time.time()
            save()
            self.notify(now)
        emit({"t": "head", "agent": self.head()})

    def notify(self, now):
        """窓を閉じていても届くように、通知は画面ではなくここから出す"""
        word = {"done": "完了", "ask": "判断待ち", "wait": "判断待ち", "fail": "判断待ち（途中で止まりました）"}.get(now)
        if not word or self.id in viewing:
            return
        first = next((e["text"] for e in self.log if e["who"] == "me"), "")
        title = (self.title or first.split("\n")[0])[:40]
        where = "なんでも" if self.folder == str(HOME) else Path(self.folder).name
        desktop_notice(f"{word}：{where}", title)

    def add(self, who, text):
        entry = {"who": who, "text": text}
        self.log = (self.log + [entry])[-400:]
        emit({"t": "log", "id": self.id, "entry": entry})
        save()

    def start(self):
        cmd = [CLAUDE, "-p", "--input-format", "stream-json", "--output-format", "stream-json", "--verbose",
               "--include-partial-messages", "--permission-prompt-tool", "stdio", "--permission-mode", "auto", "--prompt-suggestions", "true"]
        extra = ASK_RULE
        if self.cwd != self.folder:
            extra += f"\n\nこの仕事の作業フォルダは {self.folder} です。指定がなければここで作業してください。"
            rules = Path(self.folder) / "CLAUDE.md"
            if rules.is_file():
                extra += f"\n\nこのフォルダの決まり（{rules}）:\n" + rules.read_text()[:60000]
        cmd += ["--append-system-prompt", extra]
        if self.session:
            cmd += ["--resume", self.session]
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

    def ask_claude(self, name, subtype):
        """Claude Code自身に情報を聞く（会話の量は増えない）。答えは handle の control_response に届く"""
        self.write({"type": "control_request", "request_id": f"{name}-{uuid.uuid4().hex}",
                    "request": {"subtype": subtype}})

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

    def interrupt(self):
        with lock:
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
                if self.model:
                    set_plan(windows={**plan.get("windows", {}), self.model: got["maxTokens"]})
                self.changed()
                save()
        elif t == "rate_limit_event":
            w = (d.get("rate_limit_info") or {}).get("unifiedWindows") or {}
            limits = {k: {"used": round(v["utilization"] * 100), "reset": v.get("resetsAt")}
                      for k, v in w.items() if v.get("utilization") is not None}
            if limits:
                set_plan(limits=limits)
        elif t == "assistant" and not d.get("parent_tool_use_id"):
            self.model = d["message"].get("model") or self.model
            if self.status != "run":
                self.status = "run"
                self.changed()
            for b in d["message"]["content"]:
                if b["type"] == "text" and b["text"].strip():
                    self.live = ""
                    self.add("claude", b["text"])
                elif b["type"] == "tool_use":
                    self.doing = TOOLS.get(b["name"], "作業中")
                    if b["name"] == "Skill":
                        self.skill(b["input"].get("skill", ""))
                    elif b["name"] in ("Agent", "Task"):
                        self.helpers[b["id"]] = {"kind": "手分け", "name": b["input"].get("description") or "作業",
                                                 "since": time.time()}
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
            elif bad:
                self.status = "fail"
                self.add("err", str(d.get("result") or "途中で止まりました。"))
            else:
                last = next((e["text"] for e in reversed(self.log) if e["who"] != "err"), "")
                self.status = "wait" if self.log and self.log[-1]["who"] == "claude" and asks(last) else "done"
            self.halted, self.doing = False, ""
            try:
                self.ask_claude("context", "get_context_usage")
            except OSError:  # もう終了していたら、前の値のまま
                pass
            self.changed()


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
        self.send_header("Content-Security-Policy", "default-src 'none'; img-src data:; script-src 'unsafe-inline'; "
                         "style-src 'unsafe-inline'; connect-src 'self'; base-uri 'none'; form-action 'none'")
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
        elif path == "/folders":
            ROOTS[0].mkdir(exist_ok=True)
            self.reply(200, sorted({p.name for r in ROOTS if r.is_dir() for p in r.iterdir()
                                    if p.is_dir() and p.name[0] != "."}))
        elif path == "/files":
            q = parse_qs(urlparse(self.path).query)
            a = agents.get(q.get("id", [""])[0])
            self.reply(200, find_files(a, q.get("q", [""])[0]) if a else [])
        elif path == "/docs":
            self.reply(200, documents())
        elif path == "/account":
            self.reply(200, account.info())
        elif path == "/doc":
            try:
                f, row = document(parse_qs(urlparse(self.path).query).get("id", [""])[0])
                self.reply(200, {**row, "stamp": stamp(f), "text": f.read_text() if f.exists() else ""})
            except (OSError, ValueError) as e:
                self.reply(400, {"error": str(e)})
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
            q.put({"t": "all", "page": page(), "plan": plan, "voice": whisper.kind(), "commands": commands, "agents": [a.full() for a in agents.values()]})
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
            with lock:
                same = sum(a.folder == str(folder) for a in agents.values())
                a = Agent((name or "なんでも") + (f" {same + 1}" if same else ""), str(folder), **old)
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
        if path == "/account":
            {"login": account.login, "cancel": account.cancel, "logout": account.logout,
             "code": lambda: account.code(b["code"])}[b["do"]]()
            return
        a = agents[b["id"]]
        if path == "/send":
            a.send(b.get("text", ""), b.get("images", []))
        elif path == "/answer":
            a.answer(b["ask"], b)
        elif path == "/stop":
            a.interrupt()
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


def shutdown(*_):
    save()
    for a in list(agents.values()):
        a.close()
    whisper.stop()
    time.sleep(0.3)
    os._exit(0)


def page():
    return str((HERE / "index.html").stat().st_mtime_ns)


def watch():
    """自分のファイルが直されたら、自分で新しくなる。
    画面はすぐ知らせて読み直させる。受付は、作業中・判断待ちの会話がなくなってから入れ替わる。"""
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
                if any(a.asks or a.status == "run" for a in agents.values()):
                    continue
                save()
                for a in agents.values():
                    a.close()
                whisper.stop()
                os.execv(sys.executable, [sys.executable, str(me), "serve"])
        except OSError:
            continue


def serve():
    srv = ThreadingHTTPServer(("127.0.0.1", PORT), Web)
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
    signal.signal(signal.SIGTERM, lambda *_: threading.Thread(target=shutdown).start())
    fill_in()
    threading.Thread(target=look_up, daemon=True).start()
    threading.Thread(target=watch, daemon=True).start()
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
        open_window(url)
