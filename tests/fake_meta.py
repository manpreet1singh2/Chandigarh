"""A local stand-in for graph.facebook.com and rupload.facebook.com. Nothing here can reach Meta."""
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse


class FakeMeta:
    def __init__(self):
        self.ig, self.fb, self.uploads, self.captions, self.calls = [], [], {}, {}, []
        self.fail = {}  # path fragment -> list of (status, body) to return first
        self.expired, self.drop_publish_reply, self.name, self.user = False, False, "Update24 Chandigarh", "update24chandigarh"
        outer = self

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def reply(self, obj, code=200):
                raw = json.dumps(obj).encode()
                self.send_response(code)
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

            def handle_any(self):
                u = urlparse(self.path)
                body = self.rfile.read(int(self.headers.get("Content-Length") or 0))
                q = {k: v[0] for k, v in parse_qs(u.query).items()}
                if "upload" not in u.path:
                    q.update({k: v[0] for k, v in parse_qs(body.decode()).items()})
                outer.calls.append((self.command, u.path, q))
                for frag, answers in outer.fail.items():
                    if frag in u.path and answers:
                        code, obj = answers.pop(0)
                        return self.reply(obj, code)
                if outer.expired:
                    return self.reply({"error": {"code": 190, "message": "Session has expired"}}, 400)
                self.reply(*outer.route(self.command, u.path.strip("/"), q, body, self.headers))

            do_GET = do_POST = handle_any

        self.srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()
        self.url = f"http://127.0.0.1:{self.srv.server_port}"

    def route(self, method, path, q, body, headers):
        if "upload/" in path:
            assert int(headers["file_size"]) == len(body) and headers["Authorization"].startswith("OAuth ")
            self.uploads[path.rsplit("/", 1)[-1]] = len(body)
            return {"success": True}, 200
        if path == "me/accounts":
            return {"data": [{"id": "OTHER", "name": "Some Other Page"}, {"id": "PAGE", "name": self.name, "instagram_business_account": {"id": "IG"}}]}, 200
        if path == "PAGE":
            return {"name": self.name, "access_token": "page-token", "instagram_business_account": {"id": "IG"}}, 200
        if path == "IG":
            return {"username": self.user, "followers_count": 12}, 200
        if path == "IG/content_publishing_limit":
            return {"data": [{"quota_usage": 0, "config": {"quota_total": 100}}]}, 200
        if path == "IG/media" and method == "GET":
            return {"data": self.ig}, 200
        if path == "IG/media":
            cid = f"c{len(self.captions) + 1}"
            self.captions[cid] = q.get("caption", "")
            return {"id": cid}, 200
        if path == "IG/media_publish":
            if self.captions[q["creation_id"]] and not any(m["id"] == f"m-{q['creation_id']}" for m in self.ig):
                self.ig.append({"id": f"m-{q['creation_id']}", "caption": self.captions[q["creation_id"]], "permalink": "https://instagram.com/reel/x"})
            if self.drop_publish_reply:
                self.drop_publish_reply = False
                return {"error": {"code": 2, "message": "temporary"}}, 500
            return {"id": f"m-{q['creation_id']}"}, 200
        if path == "PAGE/video_stories":
            return ({"video_id": "vs1"} if q["upload_phase"] == "start" else {"success": True, "post_id": "ps1"}), 200
        if path == "PAGE/video_reels" and method == "GET":
            return {"data": self.fb}, 200
        if path == "PAGE/video_reels":
            if q["upload_phase"] == "start":
                return {"video_id": f"v{len(self.fb) + 1}"}, 200
            self.fb.append({"id": q["video_id"], "description": q["description"], "permalink_url": "/reel/1"})
            return {"success": True}, 200
        if path.startswith("c"):
            return {"status_code": "FINISHED"}, 200
        if path.startswith("m-") and path.endswith("insights"):
            return {"data": [{"name": k, "values": [{"value": 10}]} for k in q["metric"].split(",")]}, 200
        if path.startswith("m-"):
            return {"id": path, "permalink": "https://instagram.com/reel/x"}, 200
        return {"status": {"video_status": "ready"}, "permalink_url": "/reel/1", "data": []}, 200
