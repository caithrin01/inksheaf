"""Regression test for the relay's archive paging.

Since late November 2026 Substack pages the archive by an opaque cursor and refuses offset
(HTTP 400; measured 2026-12-01). The relay follows the cursor; callers that page by post
count (the press) get the page that starts at that count. Earlier history:

Substack's first archive page answers 23 posts for limit=25 (every host measured on
2026-09-01), and offset counts posts, so reading fixed offsets 0, 25, 50 skips raw posts
23 and 24: two real, public posts vanished from every relay-served preview (14 of 30
random hosts, all +2 against an independent read). The relay must page by the count read
so far. Runs without Modal: the module's Modal objects are stubbed before import.

    python3 services/test_relay_paging.py
"""
import sys
import types
from datetime import datetime, timedelta, timezone

# archive_relay builds Modal objects at import; give it inert stand-ins
_modal = types.ModuleType("modal")


class _App:
    def __init__(self, *a, **k): pass
    def function(self, *a, **k): return lambda f: f


class _Image:
    @staticmethod
    def debian_slim(*a, **k): return _Image()
    def pip_install(self, *a, **k): return self


class _Dict:
    @staticmethod
    def from_name(*a, **k): return {}


_modal.App = _App
_modal.Image = _Image
_modal.Dict = _Dict
_modal.Secret = types.SimpleNamespace(from_name=lambda *a, **k: None)
_modal.fastapi_endpoint = lambda *a, **k: (lambda f: f)
sys.modules["modal"] = _modal

sys.path.insert(0, __file__.rsplit("/", 1)[0])
import archive_relay  # noqa: E402
from archive_relay import read_archive, page_at, slim  # noqa: E402

NOW = datetime(2026, 9, 1, 12, tzinfo=timezone.utc)
CUTOFF_MS = (NOW - timedelta(days=366)).timestamp() * 1000


def make_raw(n, days_apart=7):
    return [{"id": i, "title": f"post {i}",
             "post_date": (NOW - timedelta(days=i * days_apart)).isoformat().replace("+00:00", "Z")}
            for i in range(n)]


class FakeSubstack:
    """the cursor API: a page of up to 25 (the first page can be short), then an opaque cursor
    for the next; no cursor after the last page."""

    def __init__(self, raw, short={0: 23}):
        self.raw, self.short, self.calls = raw, short, []

    def __call__(self, cursor):
        start = 0 if cursor is None else int(cursor.split(":")[1])
        self.calls.append(start)
        n = self.short.get(start, 25)
        rows = self.raw[start:start + n]
        end = start + len(rows)
        return rows, (f"c:{end}" if rows and end < len(self.raw) else None)


passed = failed = 0


def check(name, cond, extra=""):
    global passed, failed
    if cond:
        passed += 1
        print(f"ok   {name}")
    else:
        failed += 1
        print(f"FAIL {name}  {extra}")


# 1. every post in the window, in order, no gaps, following the cursor
raw = make_raw(60)
fake = FakeSubstack(raw)
posts, complete = read_archive(fake, CUTOFF_MS, pause=0)
ids = [p["id"] for p in posts]
check("reading: every post in the window, in order, no gaps", ids == list(range(len(ids))) and len(ids) >= 53,
      f"got {len(ids)} ids")
check("reading: no duplicates", len(ids) == len(set(ids)))
check("reading: read to the cutoff and stopped", complete and max(ids) >= 52 and len(ids) <= 60, f"complete={complete} n={len(ids)}")
check("pages follow the cursor from the count read", fake.calls[:3] == [0, 23, 48], str(fake.calls[:4]))

# 2. a short page in the middle: the cursor still continues exactly after it
raw = make_raw(200, days_apart=1)
fake = FakeSubstack(raw, short={0: 23, 48: 20})
posts, complete = read_archive(fake, CUTOFF_MS, pause=0)
check("short page: every post, no gaps", [p["id"] for p in posts] == list(range(200)), f"n={len(posts)}")
check("short page: read to the end, complete", complete)

# 3. an archive deeper than the year: stops at the cutoff, reports complete
raw = make_raw(400, days_apart=3)
fake = FakeSubstack(raw)
posts, complete = read_archive(fake, CUTOFF_MS, pause=0)
in_window = [p for p in raw if datetime.fromisoformat(p["post_date"].replace("Z", "+00:00")).timestamp() * 1000 >= CUTOFF_MS]
check("deep archive: every post inside the window is present", all(p in posts for p in in_window), f"{len(posts)} read, {len(in_window)} in window")
check("deep archive: complete", complete)
check("deep archive: stopped within a page of the cutoff", len(posts) <= len(in_window) + 25, f"{len(posts)} read")

# 4. a year with more than 700 posts: capped and marked incomplete
raw = [dict(p, post_date=NOW.isoformat().replace("+00:00", "Z")) for p in make_raw(900, days_apart=0)]
posts, complete = read_archive(FakeSubstack(raw), CUTOFF_MS, pause=0)
check("more than 700 posts in the year: marked incomplete", not complete and len(posts) >= 700, f"complete={complete} n={len(posts)}")
check("capped read: still no gaps", [p["id"] for p in posts] == list(range(len(posts))))

# 5. an empty archive
posts, complete = read_archive(FakeSubstack([]), CUTOFF_MS, pause=0)
check("empty archive: nothing read, complete", posts == [] and complete)

# 6. page_at: offset-addressed pages for the press, over the cursor API
raw = make_raw(120)
fake = FakeSubstack(raw)
archive_relay.fetch_page = lambda host, cursor, HTTPException: fake(cursor)
archive_relay.PAGE_PAUSE = 0
archive_relay.results.clear()
got, off = [], 0
while True:
    page = page_at("x.substack.com", off, None)
    if not page:
        break
    got.extend(page)
    off += len(page)
check("page_at: paging by count reads every post once", [p["id"] for p in got] == list(range(120)), f"n={len(got)}")
check("page_at: one upstream page per call when read in order", fake.calls == [0, 23, 48, 73, 98], str(fake.calls))
archive_relay.results.clear()
fake.calls.clear()
check("page_at: an unremembered offset walks from the start", [p["id"] for p in page_at("x.substack.com", 30, None)][:1] == [30] and fake.calls == [0, 23], str(fake.calls))
archive_relay.results.clear()
check("page_at: past the end answers an empty page", page_at("x.substack.com", 500, None) == [])


# slim keeps what the editor reads (2026-09-01): the id, slug, excerpt and counts; never the body
_p = slim({"id": 42, "slug": "hello", "title": "T", "wordcount": "900", "post_date": "2026-01-02T00:00:00Z",
           "audience": "everyone", "type": "newsletter", "subtitle": "S", "truncated_body_text": "x" * 500,
           "body_html": '<img src=a><a class="footnote-anchor" href="#f1">1</a><a class="footnote-anchor" href="#f2">2</a><a href="https://x">l</a><a href="#local">n</a>'})
check("slim keeps the id", _p.get("id") == 42)
check("slim keeps the slug", _p.get("slug") == "hello")
check("slim counts footnotes", _p.get("footnotes") == 2)
check("slim counts external links only", _p.get("links") == 1)
check("slim counts images", _p.get("images") == 1)
check("slim drops the body", "body_html" not in _p)
check("slim trims the excerpt", len(_p.get("truncated_body_text", "")) == 160)

print(f"\n{passed} pass, {failed} fail")
sys.exit(1 if failed else 0)
