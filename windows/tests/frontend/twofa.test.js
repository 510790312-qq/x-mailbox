import fs from "node:fs/promises";
import path from "node:path";

import { expect, test } from "vitest";

import { filterTwofaEntries } from "../../mail_manager/static/js/app.js";


test("2FA search filters by account and issuer", () => {
  const entries = [
    { account: "alice", issuer: "GitHub" },
    { account: "bob@example.com", issuer: "" },
  ];
  expect(filterTwofaEntries(entries, "")).toHaveLength(2);
  expect(filterTwofaEntries(entries, "ali")).toEqual([entries[0]]);
  expect(filterTwofaEntries(entries, "github")).toEqual([entries[0]]);
  expect(filterTwofaEntries(entries, "zzz")).toEqual([]);
});

test("bottom nav has 2FA between 令牌失效 and 设置, view is separate", async () => {
  const html = await fs.readFile(
    path.resolve("mail_manager/static/index.html"), "utf8");
  const navOrder = [...html.matchAll(/data-nav="([^"]+)"/g)]
    .map((match) => match[1]);
  expect(navOrder).toEqual(["all", "bound", "invalid", "2fa", "mine"]);
  expect(html).toContain('id="twofa-view"');
  expect(html).toContain('id="twofa-import-text"');
  expect(html).toContain('id="open-twofa"');
});

import { isOtpauthText } from "../../mail_manager/static/js/app.js";

test("only otpauth totp QR content is accepted for scanning", () => {
  expect(isOtpauthText("otpauth://totp/GitHub:alice?secret=ABC")).toBe(true);
  expect(isOtpauthText("https://example.com")).toBe(false);
  expect(isOtpauthText("otpauth://hotp/alice?secret=ABC")).toBe(false);
  expect(isOtpauthText("")).toBe(false);
});

test("scan UI exists and QR decoder is bundled locally", async () => {
  const html = await fs.readFile(
    path.resolve("mail_manager/static/index.html"), "utf8");
  expect(html).toContain('id="twofa-scan"');
  expect(html).toContain("扫描添加");
  expect(html).toContain('id="twofa-video"');
  expect(html).toContain('src="/static/js/vendor/jsqr.js"');
  expect(html).not.toMatch(/https?:\/\/[^"]*jsqr/i);
});
