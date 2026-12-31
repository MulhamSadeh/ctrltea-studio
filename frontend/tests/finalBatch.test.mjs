import test from "node:test";
import assert from "node:assert/strict";
import {
  fingerprint,
  gaps,
  position,
  review,
  submitFinal,
  processBatch,
} from "../src/finalBatch.ts";

const item = (n, extras = {}) => ({
  file: new File([String(n)], "تحكم1 المحاضرة (" + n + ").pdf"),
  course: "تحكم1",
  position: n,
  value: String(n),
  matches: true,
  digest: String(n),
  included: true,
  corrected: false,
  ...extras,
});
const empty = { existing: [], ambiguous: [] };
const old = { lecture_id: "abc", position: 2, revision: 4, digest: "abc" };
const preview = { ...empty, existing: [old] };

test("Arabic edits, bounds and numeric sorting", () => {
  assert.equal(position(" ۰۰٠٢ "), 2);
  for (const invalid of ["", "1.5", "2e3", "0", "2147483648", "تحكم1"])
    assert.equal(position(invalid), 0);
  assert.deepEqual(
    review(
      [11, 1, 10, 2].map((n) => item(n)),
      empty,
      false,
    ).map((r) => r.n),
    [1, 2, 10, 11],
  );
  assert.equal(gaps([1, 2, 10, 11, 2147483647]), "3–9، 12–2147483646");
});
test("duplicate names, positions, contents, exclusions and corrections", () => {
  const a = item(1),
    b = item(1, { digest: "other" });
  assert.ok(
    review([a, b], empty, false).every((r) => r.issue.includes("رقم مكرر")),
  );
  b.value = "٢";
  assert.ok(review([a, b], empty, false).every((r) => !r.issue));
  b.digest = a.digest;
  assert.ok(
    review([a, b], empty, false).every((r) => r.issue.includes("محتوى")),
  );
  b.included = false;
  assert.equal(review([a, b], empty, false).filter((r) => !r.issue).length, 1);
  assert.ok(review([a], { ...empty, ambiguous: [1] }, false)[0].issue);
});
test("mismatch and malformed names require explicit correction", () => {
  for (const course of ["تحكم2", ""]) {
    const a = item(3, { course, matches: false });
    assert.ok(review([a], empty, false)[0].issue);
    a.corrected = true;
    assert.equal(review([a], empty, false)[0].issue, "");
  }
});
test("SHA-256 and exact match skip even with replacement enabled", async () => {
  const hash = await fingerprint(new File(["abc"], "a.pdf"));
  assert.equal(
    hash,
    "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad",
  );
  assert.ok(review([item(2, { digest: old.digest })], preview, true)[0].same);
});
test("replacement is opt-in and pins the reviewed revision", async () => {
  const a = item(2);
  assert.ok(review([a], preview, false)[0].issue);
  assert.equal(review([a], preview, true)[0].issue, "");
  await submitFinal(
    async (path, { body }) => {
      assert.equal(body.get("expected"), "4");
      assert.equal(body.get("expected_lid"), "abc");
      assert.equal(body.get("confirm"), "true");
    },
    "/finals",
    a,
    2,
    old,
    true,
  );
});
test("retry uses stored revision without uploading another copy", async () => {
  const result = await submitFinal(
    async (path, options) => {
      assert.equal(path, "/finals/abc/retry?revision=4");
      assert.equal(options.body, undefined);
      return [old];
    },
    "/finals",
    item(2, { result: old }),
    2,
    old,
    true,
  );
  assert.equal(result, old);
});

test("20 concurrent uploads, isolated failure, retry and progress", async () => {
  const items = Array.from({ length: 20 }, (_, i) => item(i + 1));
  const rows = review(items, empty, false);
  let running = 0,
    peak = 0,
    completed = 0;
  const report = (id, change, count) => {
    Object.assign(items[id], change);
    completed = count;
  };
  await processBatch(
    rows,
    async ({ n }) => {
      peak = Math.max(peak, ++running);
      await new Promise((resolve) => setTimeout(resolve, 1));
      running--;
      if (n === 4) throw new Error("offline");
      return { index_state: "ready" };
    },
    report,
  );
  assert.equal(peak, 3);
  assert.equal(completed, 20);
  assert.equal(items.filter((i) => i.result).length, 19);
  assert.equal(items[3].error, "offline");
  await processBatch(
    rows.filter((r) => r.item.error),
    async () => ({ index_state: "ready" }),
    report,
  );
  assert.equal(completed, 1);
  assert.ok(items.every((i) => i.result && !i.error && !i.active));
});

test("bad inputs do not block a valid lecture with the same number", () => {
  const valid = item(1);
  const oversized = item(1, {
    file: { name: "large.docx", size: 41 * 1024 ** 2 },
  });
  const mismatch = item(1, { matches: false });
  const rows = review([valid, oversized, mismatch], empty, false);
  assert.deepEqual(
    rows.filter((r) => !r.issue).map((r) => r.item),
    [valid],
  );
});
