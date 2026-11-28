"""Offline tests for check_comments.py (mocked YouTube; no key, no network).
Run: python -m unittest discover -s tests -v"""
import json, os, sys, tempfile, unittest
from unittest import mock
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
os.environ["YOUTUBE_API_KEY"] = "TESTKEY-not-a-real-key-0000"
import check_comments as cc

NOW = "2026-11-28T19:00:00Z"
KEY_IN_ERROR = "quota or key=" + "TESTKEY-not-a-real-key-0000"


def live(ids):
    return {"updatedAt": NOW, "shows": [{"videoId": i, "title": f"T{i}"} for i in ids]}


def thread(author, text, likes=0, published="2026-11-27T10:00:00Z"):
    return {"snippet": {"topLevelComment": {"snippet": {
        "authorDisplayName": author,
        "authorProfileImageUrl": f"https://example.com/{author}.jpg",
        "textDisplay": text,
        "likeCount": likes,
        "publishedAt": published,
    }}}}


class Resp:
    def __init__(self, j=None, code=200, text=""):
        self._j, self.status_code, self.text = j, code, text or json.dumps(j or {})
    def json(self):
        return self._j


class Session:
    def __init__(self, handler):
        self.handler = handler
        self.calls = []
    def get(self, url, params=None, timeout=None):
        self.calls.append((url, dict(params or {})))
        return self.handler(url, dict(params or {}))


class T(unittest.TestCase):
    def test_video_ids_cap_and_dedupe(self):
        ids = [f"id{n:02d}xxxxxxx"[:11] for n in range(30)]
        ids_dup = [ids[0], ids[0]] + ids
        got = cc.video_ids_from_live(live(ids_dup))
        self.assertEqual(len(got), 25)
        self.assertEqual(got[0], ids[0])
        self.assertEqual(len(set(got)), 25)

    def test_parse_threads_and_skip_empty(self):
        body = {"items": [
            thread("Ann", "Hello", 4),
            thread("Bob", "  ", 1),
            {"snippet": {}},
            "nope",
            thread("Cam", "Nice", "3"),
        ]}
        out = cc.parse_threads(body)
        self.assertEqual(len(out), 2)
        self.assertEqual(out[0], {
            "author": "Ann", "avatar": "https://example.com/Ann.jpg",
            "text": "Hello", "likes": 4, "publishedAt": "2026-11-27T10:00:00Z",
        })
        self.assertEqual(out[1]["likes"], 3)
        self.assertEqual(cc.parse_threads({}), [])
        self.assertEqual(cc.parse_threads("x"), [])

    def test_disabled_and_errors_are_empty_lists(self):
        def handler(url, params):
            vid = params["videoId"]
            if vid == "disabled001":
                return Resp({"error": {"errors": [{"reason": "commentsDisabled"}]}}, 403)
            if vid == "boom0000001":
                return Resp({"error": {"message": KEY_IN_ERROR}}, 500)
            if vid == "ok000000001":
                return Resp({"items": [thread("Ann", "Hi")]})
            return Resp({}, 404)
        sess = Session(handler)
        doc = cc.build(live(["ok000000001", "disabled001", "boom0000001"]), NOW, sess)
        self.assertEqual(list(doc["videos"]), ["ok000000001", "disabled001", "boom0000001"])
        self.assertEqual(len(doc["videos"]["ok000000001"]), 1)
        self.assertEqual(doc["videos"]["disabled001"], [])
        self.assertEqual(doc["videos"]["boom0000001"], [])
        self.assertEqual(doc["updatedAt"], NOW)
        # The request sent the key as a param, but nothing we write does.
        self.assertIn("key", sess.calls[0][1])

    def test_write_scrubs_key_and_refuses_key_pattern(self):
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "comments.json")
            doc = {"updatedAt": NOW, "videos": {"v1": [
                {"author": "A", "avatar": "", "text": "saw " + cc.KEY, "likes": 0, "publishedAt": ""}
            ]}}
            cc.write_out(path, doc)
            text = open(path).read()
            self.assertNotIn(cc.KEY, text)
            self.assertIn("***", text)
            j = json.loads(text)
            self.assertEqual(j["videos"]["v1"][0]["text"], "saw ***")

    def test_fresh_old_is_reused_without_http(self):
        old = {"updatedAt": "2026-11-28T18:30:00Z", "videos": {"a": [
            {"author": "A", "avatar": "", "text": "kept", "likes": 1, "publishedAt": ""}
        ]}}
        self.assertTrue(cc.is_fresh(old, "2026-11-28T19:00:00Z", cc.DEFAULT_MAX_AGE))
        self.assertFalse(cc.is_fresh(old, "2026-11-28T20:00:01Z", cc.DEFAULT_MAX_AGE))
        self.assertFalse(cc.is_fresh({"updatedAt": NOW}, NOW, cc.DEFAULT_MAX_AGE))
        with tempfile.TemporaryDirectory() as d:
            live_p = os.path.join(d, "live.json")
            old_p = os.path.join(d, "old.json")
            out_p = os.path.join(d, "comments.json")
            json.dump(live(["aaaaaaaaaaa"]), open(live_p, "w"))
            json.dump(old, open(old_p, "w"))
            with mock.patch.object(sys, "argv",
                    ["x", "--live", live_p, "--out", out_p, "--old", old_p,
                     "--max-age-seconds", "3600"]), \
                 mock.patch.object(cc.requests, "Session", side_effect=AssertionError("no http")):
                cc.main()
            j = json.load(open(out_p))
            self.assertEqual(j["videos"]["a"][0]["text"], "kept")

    def test_main_writes_and_stdout_has_no_key(self):
        def handler(url, params):
            # A 500 body that includes the key must not appear in output/logs.
            if params["videoId"] == "bad00000001":
                return Resp({"error": {"message": KEY_IN_ERROR}}, 500)
            return Resp({"items": [thread("Ann", "Hello")]})
        with tempfile.TemporaryDirectory() as d:
            live_p = os.path.join(d, "live.json")
            out_p = os.path.join(d, "comments.json")
            json.dump(live(["ok000000001", "bad00000001"]), open(live_p, "w"))
            sess = Session(handler)
            with mock.patch.object(sys, "argv", ["x", "--live", live_p, "--out", out_p, "--force"]), \
                 mock.patch.object(cc.requests, "Session", return_value=sess), \
                 mock.patch("sys.stdout") as out:
                cc.main()
            printed = "".join(c.args[0] for c in out.write.call_args_list if c.args)
            self.assertNotIn(cc.KEY, printed)
            self.assertNotIn("TESTKEY", printed)
            text = open(out_p).read()
            self.assertNotIn(cc.KEY, text)
            j = json.loads(text)
            self.assertEqual(j["videos"]["ok000000001"][0]["text"], "Hello")
            self.assertEqual(j["videos"]["bad00000001"], [])

    def test_missing_live_writes_nothing(self):
        with tempfile.TemporaryDirectory() as d:
            out_p = os.path.join(d, "comments.json")
            with mock.patch.object(sys, "argv",
                    ["x", "--live", os.path.join(d, "missing.json"), "--out", out_p]):
                cc.main()
            self.assertFalse(os.path.exists(out_p))

    def test_request_params(self):
        seen = {}
        def handler(url, params):
            seen.update(params)
            self.assertEqual(url, cc.YT)
            self.assertNotIn("key=", url)
            return Resp({"items": []})
        cc.fetch_one("abcdefghijk", Session(handler))
        self.assertEqual(seen["part"], "snippet")
        self.assertEqual(seen["videoId"], "abcdefghijk")
        self.assertEqual(seen["order"], "relevance")
        self.assertEqual(seen["maxResults"], 20)
        self.assertEqual(seen["textFormat"], "plainText")
        self.assertEqual(seen["key"], cc.KEY)


if __name__ == "__main__":
    unittest.main()
