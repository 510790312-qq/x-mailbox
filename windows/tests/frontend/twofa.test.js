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

test("bottom nav has 2FA between 失效 and 设置, view is separate", async () => {
  const html = await fs.readFile(
    path.resolve("mail_manager/static/index.html"), "utf8");
  const navOrder = [...html.matchAll(/data-nav="([^"]+)"/g)]
    .map((match) => match[1]);
  expect(navOrder).toEqual(["all", "bound", "invalid", "2fa", "sms", "mine"]);
  const navLabels = [...html.matchAll(/data-nav="[^"]+"[\s\S]*?<span>([^<]+)<\/span>/g)]
    .map((match) => match[1]);
  expect(navLabels).toEqual(["账号", "已绑定", "失效", "2FA", "接码", "设置"]);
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

test("bottom nav order includes 接码 after 2FA, sms view separate", async () => {
  const html = await fs.readFile(
    path.resolve("mail_manager/static/index.html"), "utf8");
  const navOrder = [...html.matchAll(/data-nav="([^"]+)"/g)]
    .map((match) => match[1]);
  expect(navOrder).toEqual(
    ["all", "bound", "invalid", "2fa", "sms", "mine"]);
  expect(html).toContain('id="sms-view"');
  expect(html).toContain('id="sms-import-text"');
  expect(html).toContain('id="sms-refresh-all"');
  expect(html).toContain('id="open-sms"');
});

test("sticky account header sticks flush to top on Android", async () => {
  const css = await fs.readFile(
    path.resolve("mail_manager/static/styles.css"), "utf8");
  // Native root already pads for the status bar; adding
  // env(safe-area-inset-top) again left a gap rows scrolled through.
  expect(css).toMatch(
    /body\.has-bottom-nav \.sticky-account-header \{\s*top: 0 !important;/);
  expect(css).toMatch(
    /body\.has-bottom-nav thead th \{\s*top: var\(--sticky-header-height/);
  expect(css).toMatch(
    /body\.has-bottom-nav \.sticky-account-header \{[^}]*z-index: 8 !important;/);
  expect(css).toMatch(
    /body\.has-bottom-nav \.sticky-account-header \{[^}]*background: var\(--paper-light\) !important;/);
});

test("PC sticky thead sticks below topbar+search, not into the list", async () => {
  const css = await fs.readFile(
    path.resolve("mail_manager/static/styles.css"), "utf8");
  const js = await fs.readFile(
    path.resolve("mail_manager/static/js/app.js"), "utf8");
  // overflow-x:auto on .table-scroll made it the thead's scroll
  // container, pushing the header row into the middle of the list
  // (freddy PC screenshot 2026-12-25). Wide PC must be visible,
  // like Android already was.
  expect(css).toMatch(
    /@media \(min-width: 1024px\) \{\s*body:not\(\.has-bottom-nav\) \.table-scroll \{ overflow: visible !important; \}/);
  // Sticky topbar occupies the viewport top on PC: the account
  // header block sticks below it and the thead flush below both,
  // opaque, so no rows show above or are covered by the header.
  expect(css).toMatch(
    /body:not\(\.has-bottom-nav\) \.sticky-account-header \{\s*top: var\(--topbar-height, 76px\) !important;/);
  expect(css).toMatch(
    /body:not\(\.has-bottom-nav\) thead th \{[^}]*top: calc\(var\(--topbar-height, 76px\) \+\s*var\(--sticky-header-height, 176px\)\) !important;[^}]*z-index: 5 !important;[^}]*background: #f1f6f2 !important;/);
  // Narrow PC keeps horizontal table scroll; thead must not stick
  // inside that container and cover rows.
  expect(css).toMatch(
    /@media \(max-width: 1023px\) \{\s*body:not\(\.has-bottom-nav\) thead th \{ position: static !important; \}/);
  // Topbar height is measured at runtime, not estimated.
  expect(js).toContain('"--topbar-height"');
  expect(js).toContain('".topbar", ".sticky-account-header"');
});

test("account columns: code/actions fit content, email shrinks", async () => {
  const css = await fs.readFile(
    path.resolve("mail_manager/static/styles.css"), "utf8");
  expect(css).toMatch(/td\.account-code, th:nth-child\(5\) \{[^}]*width: 1% !important;[^}]*min-width: min-content;[^}]*white-space: nowrap !important;/);
  expect(css).toMatch(/td\.account-actions, th:nth-child\(6\) \{[^}]*width: 1% !important;[^}]*white-space: nowrap !important;/);
  expect(css).toMatch(/td\.account-email, th:nth-child\(2\) \{[^}]*width: 100% !important;[^}]*max-width: 0 !important;/);
  expect(css).toMatch(/\.account-email-link \{[^}]*text-overflow: ellipsis;/);
  expect(css).toMatch(/th:nth-child\(1\), td:nth-child\(1\) \{[^}]*width: 34px;/);
});

test("mail dialog title smaller, close button right-aligned", async () => {
  const css = await fs.readFile(
    path.resolve("mail_manager/static/styles.css"), "utf8");
  expect(css).toMatch(/\.mail-dialog-heading h2 \{[^}]*font-size: clamp\(\.95rem, 4\.2vw, 1\.25rem\) !important;/);
  expect(css).toMatch(/\.mail-dialog-heading \.icon-button \{[^}]*margin-left: auto;/);
  expect(css).toMatch(/\.mail-dialog-heading \{[^}]*flex-wrap: nowrap;/);
});
