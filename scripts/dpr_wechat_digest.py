"""Build a compact WeChat digest from newly listed public arXiv papers."""
import argparse
from datetime import datetime, timedelta, timezone
from html.parser import HTMLParser
import json
import os
from pathlib import Path
import re
import subprocess
from urllib.parse import quote, urlencode, urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener
import yaml

ARXIV_ID = re.compile(r"^(\d{4}\.\d{4,5}|[a-z][a-z0-9.-]*/\d{7})(?:v\d+)?(?:$|[-/?#])", re.I)
CN_NAMES = {
    "implicit-rl": "强化学习与隐式推理",
    "multi-agent": "多智能体协同",
    "rsi-agents": "自进化智能体",
}

class Sidebar(HTMLParser):
    def __init__(self, markdown):
        super().__init__()
        self.papers = {}
        self.feed(markdown)

    def handle_starttag(self, tag, pairs):
        attrs = dict(pairs)
        if tag != "a" or not attrs.get("data-sidebar-item"):
            return
        item = json.loads(attrs["data-sidebar-item"])
        url = urlsplit(item.get("link") or "")
        if url.scheme != "https" or url.hostname not in {"arxiv.org", "www.arxiv.org"}:
            return
        path = url.path.removeprefix("/abs/") if url.path.startswith("/abs/") else ""
        match = ARXIV_ID.match(path)
        if not match or not item.get("title"):
            return
        key = match[1].lower()
        record = self.papers.setdefault(key, {"title": item["title"], "topics": {}, "id": key})
        try:
            score = float(item.get("score") or 0)
        except (TypeError, ValueError):
            score = 0
        for label in item.get("tags") or []:
            if label.get("kind") != "query" or not label.get("label"):
                continue
            name = label["label"]
            current = record["topics"].get(name)
            if current is None or score > current[0]:
                record["topics"][name] = (score, item.get("evidence") or "")

def one_line(value, limit):
    value = " ".join(str(value).split())
    if len(value) > limit:
        value = value[:limit - 1] + "…"
    return re.sub(r"([\\\x60*_{}\[\]<>!|])", r"\\\1", value)

def make_digest(before, after, profiles):
    fresh = [p for k, p in after.items() if k not in before]
    used = set()
    sections = []
    for profile in profiles:
        tag = profile["tag"]
        choices = sorted((p for p in fresh if tag in p["topics"] and p["id"] not in used),
                         key=lambda p: (-p["topics"][tag][0], p["id"]))
        if not choices:
            continue
        heading = CN_NAMES.get(tag, profile.get("description") or tag)
        group = ["## " + one_line(heading, 48)]
        for paper in choices[:3]:
            used.add(paper["id"])
            score, evidence = paper["topics"][tag]
            link = "https://arxiv.org/abs/" + quote(paper["id"], safe="/.")
            title = one_line(paper["title"], 155)
            why = one_line(evidence, 100)
            suffix = "：" + why if why else ""
            group.append(f"- [{title}]({link}) · {score:g} 分{suffix}")
        sections.append("\n\n".join(group))
    return "\n\n".join(sections)

class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None

def send(title, body):
    key = os.environ.get("SERVERCHAN_SENDKEY", "")
    if not re.fullmatch(r"SCT[A-Za-z0-9]+", key):
        raise SystemExit("缺少有效的 SERVERCHAN_SENDKEY（需要 Server酱 Turbo 密钥）。")
    # Do not print the request URL, raw responses, or exception details.
    req = Request(f"https://sctapi.ftqq.com/{key}.send",
                  data=urlencode({"title": title, "desp": body}).encode(),
                  method="POST")
    try:
        with build_opener(NoRedirect).open(req, timeout=25) as response:
            result = json.load(response)
    except Exception:
        raise SystemExit("Server酱请求失败或状态未知；请先检查微信，避免重复发送。") from None
    if not isinstance(result, dict) or result.get("code") != 0:
        raise SystemExit("Server酱未接受推送；请核对密钥、通道和发送额度。")
    print("Server酱已接受推送请求；实际送达请在微信确认。")

def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--before-ref", required=True)
    parser.add_argument("--preview", action="store_true")
    args = parser.parse_args()
    previous = subprocess.run(["git", "show", f"{args.before_ref}:docs/_sidebar.md"],
                              check=True, capture_output=True, text=True, encoding="utf-8").stdout
    after = Sidebar(Path("docs/_sidebar.md").read_text(encoding="utf-8")).papers
    config = yaml.safe_load(Path("config.yaml").read_text(encoding="utf-8"))
    profiles = [p for p in config["subscriptions"]["intent_profiles"]
                if p.get("enabled", True) and p.get("tag")]
    body = make_digest({} if args.preview else Sidebar(previous).papers, after, profiles)
    if not body:
        print("没有符合现有订阅的新论文，跳过推送。")
        return
    if args.preview:
        print(body)
        return
    date = datetime.now(timezone(timedelta(hours=8))).date()
    send(f"论文日报 · {date:%Y-%m-%d}", body)

if __name__ == "__main__":
    main()
