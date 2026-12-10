"""盲评小服务：保存“好”票与建议，并提供实时统计页。

用法：
    python scripts/judge_review_server.py --session data/golden/judge/session-01

页面：
    http://127.0.0.1:8910/review.html
    http://127.0.0.1:8910/summary.html

只绑定本机；不提供 mapping.json，避免盲评泄漏。
"""

from __future__ import annotations

import argparse
import csv
import io
import json
import os
import threading
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlparse

ROOT = Path(__file__).resolve().parents[1]


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="盲评小服务")
    parser.add_argument(
        "--session",
        default=os.environ.get("SESSION_DIR", ""),
        help="session 目录；也可用 SESSION_DIR",
    )
    parser.add_argument("--host", default=os.environ.get("HOST", "127.0.0.1"))
    parser.add_argument(
        "--port", type=int, default=int(os.environ.get("PORT", "8910"))
    )
    parser.add_argument(
        "--store-path",
        default=os.environ.get("STORE_PATH", ""),
        help="评分存储路径；云端请指向持久卷，例如 /data/ratings_store.json",
    )
    return parser.parse_args()


class RatingStore:
    def __init__(self, session: Path, store_path: Path | None = None) -> None:
        self.session = session
        self.path = store_path or session / "ratings_store.json"
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.lock = threading.Lock()
        self.blind = json.loads(
            (session / "blind_pairs.json").read_text(encoding="utf-8")
        )
        self.pair_ids = {
            str(item.get("pair_id"))
            for item in (self.blind.get("pairs") or [])
            if item.get("pair_id")
        }

    def _load(self) -> dict:
        if not self.path.exists():
            return {}
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            return {}
        return data if isinstance(data, dict) else {}

    def _save(self, data: dict) -> None:
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(
            json.dumps(data, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        os.replace(tmp, self.path)

    def put(self, *, pair_id: str, rater: str, winner: str, suggestion: str) -> dict:
        if pair_id not in self.pair_ids:
            raise ValueError("pair_id 不存在")
        if winner not in {"A", "B", "tie"}:
            raise ValueError("winner 必须是 A/B/tie")
        rater = str(rater or "").strip()[:64]
        if not rater:
            raise ValueError("rater 不能为空")
        suggestion = str(suggestion or "")[:2000]
        with self.lock:
            data = self._load()
            pair = dict(data.get(pair_id) or {})
            pair[rater] = {
                "winner": winner,
                "suggestion": suggestion,
                "updated_at": datetime.now().isoformat(timespec="seconds"),
            }
            data[pair_id] = pair
            self._save(data)
            return pair

    def export_csv(self) -> str:
        with self.lock:
            data = self._load()
        buffer = io.StringIO()
        writer = csv.writer(buffer)
        writer.writerow(["pair_id", "rater", "winner", "suggestion"])
        for pair_id in sorted(data):
            votes = data.get(pair_id) or {}
            if not isinstance(votes, dict):
                continue
            for rater in sorted(votes):
                value = votes[rater]
                if not isinstance(value, dict):
                    continue
                writer.writerow(
                    [
                        pair_id,
                        rater,
                        value.get("winner") or "",
                        value.get("suggestion") or "",
                    ]
                )
        return buffer.getvalue()

    def summary(self) -> dict:
        with self.lock:
            data = self._load()
        pairs = []
        total_votes = 0
        for item in self.blind.get("pairs") or []:
            pair_id = str(item.get("pair_id"))
            votes = []
            for rater, value in sorted((data.get(pair_id) or {}).items()):
                if not isinstance(value, dict):
                    continue
                winner = str(value.get("winner") or "")
                if winner not in {"A", "B", "tie"}:
                    continue
                votes.append(
                    {
                        "rater": rater,
                        "winner": winner,
                        "suggestion": str(value.get("suggestion") or ""),
                    }
                )
            total_votes += len(votes)
            counts = {
                key: sum(1 for vote in votes if vote["winner"] == key)
                for key in ("A", "B", "tie")
            }
            pairs.append(
                {
                    "pair_id": pair_id,
                    "context": str(item.get("context") or ""),
                    "counts": counts,
                    "votes": votes,
                }
            )
        return {
            "schema_version": "judge_review_summary.v1",
            "pairs": pairs,
            "total_votes": total_votes,
        }


def summary_html() -> str:
    return """<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8" />
<meta name="viewport" content="width=device-width, initial-scale=1" />
<title>盲评统计</title>
<style>
  body { margin:0; background:#0d1117; color:#e6edf3;
    font:14px/1.6 -apple-system,"Noto Sans CJK SC","PingFang SC",sans-serif; }
  .wrap { max-width:900px; margin:0 auto; padding:28px 20px; }
  h1 { font-size:22px; margin:0 0 6px; }
  .muted { color:#8b98a5; }
  .pair { background:#161b22; border:1px solid #2d3a4a; border-radius:12px;
    padding:16px; margin:16px 0; }
  .counts { display:flex; gap:10px; margin:10px 0; }
  .count { background:#1c2430; border:1px solid #2d3a4a; border-radius:9px;
    padding:8px 14px; font-size:18px; font-weight:700; }
  .count span { color:#8b98a5; font-size:11px; font-weight:400; margin-left:6px; }
  .vote { border-top:1px dashed #243040; padding:8px 0; font-size:13px; }
  .tag { display:inline-block; min-width:24px; text-align:center;
    border-radius:6px; padding:1px 7px; background:#1f2d40; color:#e8c46e;
    font-weight:700; margin-right:6px; }
  .rater { color:#8b98a5; margin-right:8px; }
  .link { color:#58a6ff; font-size:13px; }
</style></head><body><div class="wrap">
<h1>盲评统计</h1>
<div class="muted">自动刷新；只显示 pair 与票数，不显示 A/B 来源映射。</div>
<p><a class="link" href="/api/export.csv">导出全部评分 CSV</a></p>
<div id="root" class="muted">加载中…</div>
</div>
<script>
async function refresh() {
  const root = document.getElementById("root");
  try {
    const response = await fetch("/api/summary");
    const data = await response.json();
    if (!data.pairs || !data.pairs.length) { root.textContent = "还没有评分"; return; }
    root.innerHTML = data.pairs.map((pair) => `
      <section class="pair">
        <div class="muted">${escapeHtml(pair.pair_id)}</div>
        <h3>${escapeHtml(pair.context || "故事对比")}</h3>
        <div class="counts">
          <div class="count">${pair.counts.A}<span>A 好</span></div>
          <div class="count">${pair.counts.B}<span>B 好</span></div>
          <div class="count">${pair.counts.tie}<span>平票</span></div>
        </div>
        ${pair.votes.length ? pair.votes.map((vote) => `
          <div class="vote">
            <span class="tag">${escapeHtml(vote.winner)}</span>
            <span class="rater">${escapeHtml(vote.rater)}</span>
            ${escapeHtml(vote.suggestion || "（未填建议）")}
          </div>`).join("") : '<div class="muted">还没有人提交</div>'}
      </section>`).join("");
  } catch (error) {
    root.textContent = "统计加载失败";
  }
}
function escapeHtml(value) {
  return String(value ?? "").replace(/[&<>"']/g, (ch) => ({
    "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;"
  }[ch]));
}
refresh();
setInterval(refresh, 2000);
</script></body></html>"""


class Handler(BaseHTTPRequestHandler):
    store: RatingStore
    session: Path

    def log_message(self, format: str, *args) -> None:  # noqa: A002
        return

    def _send(self, status: int, body: bytes, content_type: str) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _json(self, status: int, data: dict) -> None:
        self._send(
            status,
            json.dumps(data, ensure_ascii=False).encode("utf-8"),
            "application/json; charset=utf-8",
        )

    def do_GET(self) -> None:  # noqa: N802
        path = urlparse(self.path).path
        if path == "/api/summary":
            self._json(200, self.store.summary())
            return
        if path == "/api/ratings":
            self._json(200, self.store._load())
            return
        if path == "/api/export.csv":
            body = self.store.export_csv().encode("utf-8-sig")
            self.send_response(200)
            self.send_header("Content-Type", "text/csv; charset=utf-8")
            self.send_header(
                "Content-Disposition",
                'attachment; filename="ratings_all.csv"',
            )
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)
            return
        if path in {"/", "/review.html"}:
            file = self.session / "review.html"
            if not file.exists():
                self._send(404, b"review.html missing", "text/plain")
                return
            self._send(200, file.read_bytes(), "text/html; charset=utf-8")
            return
        if path == "/summary.html":
            self._send(200, summary_html().encode("utf-8"), "text/html; charset=utf-8")
            return
        self._send(404, b"not found", "text/plain")

    def do_POST(self) -> None:  # noqa: N802
        if urlparse(self.path).path != "/api/rating":
            self._send(404, b"not found", "text/plain")
            return
        try:
            length = int(self.headers.get("Content-Length") or 0)
            payload = json.loads(self.rfile.read(length) or b"{}")
            pair = self.store.put(
                pair_id=str(payload.get("pair_id") or ""),
                rater=str(payload.get("rater") or ""),
                winner=str(payload.get("winner") or ""),
                suggestion=str(payload.get("suggestion") or ""),
            )
            self._json(
                200, {"ok": True, "pair_id": payload.get("pair_id"), "votes": len(pair)}
            )
        except Exception as exc:
            self._json(400, {"ok": False, "error": str(exc)})


def main() -> int:
    args = parse_args()
    if not args.session:
        raise SystemExit("缺少 --session 或 SESSION_DIR")
    session = Path(args.session)
    if not (session / "blind_pairs.json").exists():
        raise SystemExit(f"缺少 {session / 'blind_pairs.json'}")
    if not (session / "review.html").exists():
        raise SystemExit("缺少 review.html，请先生成盲评网页")
    store_path = Path(args.store_path) if args.store_path else None
    Handler.store = RatingStore(session, store_path)
    Handler.session = session
    server = ThreadingHTTPServer((args.host, args.port), Handler)
    print(f"[review] http://{args.host}:{args.port}/review.html")
    print(f"[review] http://{args.host}:{args.port}/summary.html")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
