// Substack's public archive API, /api/v1/archive.
//
// Until late November 2026 it answered a JSON list and paged by `offset` (a post count).
// Since then (measured 2026-12-01 on every host tried: caithrin.com, slowboring.com,
// astralcodexten.com, heathercoxrichardson.substack.com) it rejects `offset` with HTTP 400
// ("param offset: Invalid value"), rejects limit above 25, and answers
// { posts: [...], nextCursor: "<opaque>" }; the next page is ?cursor=<nextCursor>.
// Every reader here goes through these helpers so either shape is read correctly.

export const ARCHIVE_PAGE = 25;

/* the rows of one archive answer, in either shape; null when it is neither */
export function archiveRows(value) {
  if (Array.isArray(value)) return value;
  if (value && typeof value === "object" && Array.isArray(value.posts)) return value.posts;
  return null;
}

/* the cursor for the page after this answer, or null at the end (and always for the old list) */
export function archiveNext(value) {
  if (!value || Array.isArray(value) || typeof value !== "object") return null;
  return typeof value.nextCursor === "string" && value.nextCursor ? value.nextCursor : null;
}

export function archiveUrl(host, { limit = ARCHIVE_PAGE, cursor = null, offset = null } = {}) {
  const q = new URLSearchParams({ sort: "new", limit: String(Math.min(limit, ARCHIVE_PAGE)) });
  if (cursor) q.set("cursor", cursor);
  else if (offset) q.set("offset", String(offset));
  return `https://${host}/api/v1/archive?${q}`;
}

/* Offset-addressed reads over cursor paging. The readers page by the count of posts received
   (a first page can answer fewer than asked); the pager remembers the cursor that continues at
   each count, per host. `url` is null when no page continues there: the archive has ended. */
export function archivePager() {
  const book = new Map();
  return {
    url(host, offset, limit = ARCHIVE_PAGE) {
      if (!offset) return archiveUrl(host, { limit });
      const cursor = book.get(`${host}|${offset}`);
      if (cursor) return archiveUrl(host, { limit, cursor });
      if (book.get(`${host}|list`)) return archiveUrl(host, { limit, offset });
      return null;
    },
    /* record an answer read at `offset`; returns its rows (null when the shape is unknown) */
    note(host, offset, value) {
      const rows = archiveRows(value);
      if (!rows) return null;
      if (Array.isArray(value)) book.set(`${host}|list`, true);
      const next = archiveNext(value);
      if (next && rows.length) book.set(`${host}|${offset + rows.length}`, next);
      return rows;
    },
  };
}
