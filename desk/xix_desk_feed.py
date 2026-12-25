#!/usr/bin/env python3
"""把 Iris 里开放、普通两档的待办和项目写成一份只读快照，给副屏和语音用。

单独一个账户运行，只有它持有 Iris 只读令牌；语音服务只读快照文件。
任何一步失败就整轮不写，旧快照超过时限后由读的一方当作不可用。
只用标准库。配置全部来自环境变量：

  XIX_DESK_BASE_URL    Iris 地址，例如 http://127.0.0.1:8600
  XIX_DESK_TOKEN_FILE  只读令牌文件
  XIX_DESK_OWNER       用户本人的 actor id，用来判断"等你"
  XIX_DESK_OUT         快照文件
  XIX_DESK_SEEN_FILE   语音服务写的设备最后联系时间，用来报设备在不在线（可空）
  XIX_DESK_EXCLUDE     不上屏的项目键，逗号分隔，可用通配符，如 webtest-*（可空，含子项目）
"""

import argparse
import fnmatch
import json
import os
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

ALLOWED = {"open", "standard"}
INTERVAL = 30
TIER_TTL = 60
GOAL_TTL = 300
MAX_PAGES = 20
SCREEN_TASKS = 3
SCREEN_PROJECTS = 8
VOICE_TASKS = 15
STATE_TEXT = {
    "waiting_me": "等用户处理",
    "stuck": "卡住了",
    "in_progress": "在做",
    "todo": "没开始",
    "unassigned": "没人接",
    "parked": "先搁着",
}
TASK_FIELDS = "id,title,state,context_key,assignee,requested_by,due_at,updated_at"


class FeedError(RuntimeError):
    pass


class Iris:
    def __init__(self, base, token):
        self.base = base.rstrip("/")
        self.token = token
        # 不读代理环境变量：令牌只能直接发给 Iris。
        self.opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))

    def get(self, path, **params):
        url = self.base + path
        if params:
            url += "?" + urllib.parse.urlencode(params)
        req = urllib.request.Request(url, headers={"Authorization": "Bearer " + self.token})
        try:
            with self.opener.open(req, timeout=10) as resp:
                body = json.load(resp)
        except urllib.error.HTTPError as exc:
            raise FeedError(f"{path} HTTP {exc.code}") from None
        except (OSError, ValueError) as exc:
            raise FeedError(f"{path} {type(exc).__name__}") from None
        if not isinstance(body, dict) or not body.get("ok"):
            raise FeedError(f"{path} 返回不是 ok")
        return body

    def pages(self, path, key, **params):
        out, cursor = [], None
        for _ in range(MAX_PAGES):
            extra = {"cursor": cursor} if cursor else {}
            body = self.get(path, limit=100, **params, **extra)
            out += body["data"][key]
            cursor = (body.get("meta") or {}).get("next_cursor")
            if not cursor:
                return out
        raise FeedError(f"{path} 页数太多")


class Cache:
    def __init__(self, clock=time.monotonic):
        self.clock, self.items = clock, {}

    def get(self, key, ttl, load):
        hit = self.items.get(key)
        if hit and self.clock() - hit[0] < ttl:
            return hit[1]
        value = load()
        self.items[key] = (self.clock(), value)
        return value


def clean(text, limit):
    """标题只当一行普通文字：去掉换行和尖括号，截断。"""
    text = " ".join(str(text or "").replace("<", "").replace(">", "").split())
    return text if len(text) <= limit else text[: limit - 1] + "…"


def quoted(key):
    return urllib.parse.quote(str(key), safe="")


def is_waiting(task, owner):
    """有人停下来等用户一句话，才算"等用户"。"""
    return task["state"] == "waiting_me" and owner in (task.get("requested_by"), task.get("assignee"))


def is_own(task, owner):
    """用户自己名下没做完的，是自己的待办。"""
    return task["state"] in ("todo", "in_progress") and task.get("assignee") == owner


def collect(iris, owner, exclude=frozenset(), cache=None, now=None):
    cache = cache or Cache()
    contexts = {}
    for c in iris.pages("/api/v2/contexts", "contexts"):
        chain = c.get("inheritance_chain") or [c["key"]]
        if c.get("permission") not in ALLOWED or c.get("missing_since"):
            continue
        if any(fnmatch.fnmatchcase(k, pat) for k in chain for pat in exclude):
            continue
        tier = cache.get(
            ("tier", c["key"]),
            TIER_TTL,
            lambda k=c["key"]: iris.get(f"/api/v2/contexts/{quoted(k)}/privacy")["data"].get("tier"),
        )
        if tier in ALLOWED:
            contexts[c["key"]] = {**c, "root": chain[-1]}

    tasks = [
        t
        for t in iris.pages("/api/v2/tasks", "tasks", fields=TASK_FIELDS)
        if t.get("context_key") in contexts and t.get("state") in STATE_TEXT
    ]
    for t in tasks:
        t["waiting"] = is_waiting(t, owner)
        t["own"] = is_own(t, owner)
    # 等用户的在前，其次卡住的，再是在做的，然后是用户自己的待办；同类里有截止日期的先，早的先。
    rank = {"stuck": 1, "in_progress": 2, "todo": 4, "unassigned": 5, "parked": 6}
    tasks.sort(
        key=lambda t: (
            0 if t["waiting"] else 3 if t["own"] and t["state"] == "todo" else rank.get(t["state"], 4),
            t.get("due_at") or "9999",
            t.get("updated_at") or "",
        )
    )

    projects = []
    for key, ctx in contexts.items():
        if ctx["root"] != key:
            continue
        own = [t for t in tasks if contexts[t["context_key"]]["root"] == key]
        goal = cache.get(
            ("goal", key),
            GOAL_TTL,
            lambda k=key: iris.get(f"/api/v2/contexts/{quoted(k)}/goal")["data"],
        )
        progress = goal.get("progress") or {}
        if goal.get("context_archived") or not (own or progress.get("total")):
            continue
        projects.append(
            {
                "name": clean(ctx.get("title") or key, 24),
                "done": int(progress.get("done") or 0),
                "total": int(progress.get("total") or 0),
                "waiting": sum(t["waiting"] for t in own),
                "doing": sum(t["state"] == "in_progress" for t in own),
                "_stuck": sum(t["state"] == "stuck" for t in own),
                "_stage": clean((goal.get("current_stage") or {}).get("title"), 40),
                "_goal": clean((goal.get("goal") or {}).get("statement"), 80),
                "_at": ctx.get("last_activity_at") or "",
            }
        )
    projects.sort(key=lambda p: p["_at"], reverse=True)
    projects.sort(key=lambda p: p["waiting"] == 0)

    waiting = [t for t in tasks if t["waiting"]]
    doing = sum(t["state"] == "in_progress" for t in tasks)
    stuck = sum(t["state"] == "stuck" for t in tasks)
    own = sum(t["own"] for t in tasks)
    screen = [t for t in tasks if t["waiting"] or t["own"] or t["state"] in ("stuck", "in_progress")]
    names = {k: clean(contexts[c["root"]]["title"], 24) if c["root"] in contexts else "" for k, c in contexts.items()}

    voice = [
        f"总数：等用户 {len(waiting)} 件，在做 {doing} 件，卡住 {stuck} 件；用户自己的待办 {own} 件。",
        "任务（按先后）：",
    ]
    for t in tasks[:VOICE_TASKS]:
        state = "用户自己的待办" if t["own"] else STATE_TEXT[t["state"]]
        due = f"，截止 {str(t['due_at'])[:10]}" if t.get("due_at") else ""
        voice.append(f"- {clean(t['title'], 60)}（{names[t['context_key']]}，{state}{due}）")
    if len(tasks) > VOICE_TASKS:
        voice.append(f"- 另有 {len(tasks) - VOICE_TASKS} 件没列出")
    voice.append("项目：")
    for p in projects:
        parts = [f"等用户 {p['waiting']}，在做 {p['doing']}，卡住 {p['_stuck']}"]
        if p["total"]:
            parts.insert(0, f"共 {p['total']} 段，过了 {p['done']} 段")
        if p["_stage"]:
            parts.append(f"当前阶段：{p['_stage']}")
        if p["_goal"]:
            parts.append(f"目标：{p['_goal']}")
        voice.append(f"- {p['name']}：" + "；".join(parts))

    return {
        "v": 1,
        "updated_at": int(time.time() if now is None else now),
        "waiting": len(waiting),
        "doing": doing,
        "stuck": stuck,
        "next": clean(screen[0]["title"], 40) if screen else "",
        "tasks": [
            {"title": clean(t["title"], 40), "state": t["state"]} for t in screen[:SCREEN_TASKS]
        ],
        "projects": [
            {k: v for k, v in p.items() if not k.startswith("_")} for p in projects[:SCREEN_PROJECTS]
        ],
        "voice": "\n".join(voice),
    }


def device_seen(path, now=None):
    """读语音服务写的文件：设备几秒前联系过、现在音量多少、是不是勿扰。读不到就不报，不影响快照。"""
    if not path:
        return {}
    try:
        body = json.loads(Path(path).read_text(encoding="utf-8"))
        out = {"seen_age": max(0, int((time.time() if now is None else now) - body["at"]))}
        if body.get("volume") is not None:
            out["volume"] = int(body["volume"])
        if body.get("quiet") is not None:
            out["quiet"] = int(bool(body["quiet"]))
        return out
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return {}


def device_settings(iris, seen, last):
    """用户在 Iris 设备页定的名称、性格、音量、勿扰。取不到就沿用上一次的。"""
    try:
        data = iris.get("/api/v2/voice-device", **seen)["data"]
        out = {"name": clean(data["name"], 12), "persona": clean(data["persona"], 500)}
        if data.get("volume") is not None:
            out["volume"] = int(data["volume"])
            out["volume_rev"] = int(data["volume_rev"])
        if data.get("quiet_rev"):
            out["quiet"] = bool(data["quiet"])
            out["quiet_rev"] = int(data["quiet_rev"])
        return out
    except (FeedError, KeyError, TypeError, ValueError):
        return last


def write_atomic(path, data):
    path = Path(path)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".desk.")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False)
        os.chmod(tmp, 0o640)
        os.replace(tmp, path)
    except BaseException:
        os.unlink(tmp)
        raise


def main():
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--once", action="store_true", help="只跑一轮；失败时退出码 1")
    once = ap.parse_args().once
    env = os.environ
    token = Path(env["XIX_DESK_TOKEN_FILE"]).read_text(encoding="utf-8").strip()
    iris = Iris(env["XIX_DESK_BASE_URL"], token)
    exclude = frozenset(k.strip() for k in env.get("XIX_DESK_EXCLUDE", "").split(",") if k.strip())
    seen_file = env.get("XIX_DESK_SEEN_FILE")
    cache, last, device = Cache(), None, {}
    while True:
        try:
            data = collect(iris, env["XIX_DESK_OWNER"], exclude, cache)
            device = device_settings(iris, device_seen(seen_file), device)
            write_atomic(env["XIX_DESK_OUT"], {**data, **device})
            status = "ok"
        except (FeedError, KeyError, TypeError, ValueError, OSError) as exc:
            # 只记类型和接口路径，不记标题和令牌
            status = f"失败：{exc if isinstance(exc, FeedError) else type(exc).__name__}"
        if status != last:
            print(status, file=sys.stderr, flush=True)
            last = status
        if once:
            return 0 if status == "ok" else 1
        time.sleep(INTERVAL)


if __name__ == "__main__":
    sys.exit(main())
