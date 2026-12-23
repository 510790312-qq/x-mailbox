import fs from "node:fs/promises";
import path from "node:path";

import { expect, test } from "vitest";


const STATIC_ROOT = path.resolve("mail_manager/static");


async function readJavaScript() {
  const directory = path.join(STATIC_ROOT, "js");
  const names = (await fs.readdir(directory)).filter((name) => name.endsWith(".js"));
  return (await Promise.all(names.map(async (name) => [
    name,
    await fs.readFile(path.join(directory, name), "utf8"),
  ])));
}


test("published HTML contains no inline executable content", async () => {
  const html = await fs.readFile(path.join(STATIC_ROOT, "index.html"), "utf8");

  expect(html).toMatch(/<form[^>]+id="login-form"[^>]+method="post"[^>]+action="\/svc\/login"/i);
  expect(html).not.toMatch(/\son[a-z]+\s*=/i);
  expect(html).not.toMatch(/<script(?![^>]+\bsrc=)[^>]*>/i);
  expect(
    html.replaceAll("http://127.0.0.1:5000/google-oauth/callback", ""),
  ).not.toMatch(/https?:\/\//i);
});


test("static modules contain no dangerous DOM or storage sinks", async () => {
  const files = await readJavaScript();

  for (const [name, source] of files) {
    expect(source, name).not.toMatch(/\.(?:innerHTML|outerHTML)\b/);
    expect(source, name).not.toMatch(/insertAdjacentHTML/);
    expect(source, name).not.toMatch(/\b(?:localStorage|sessionStorage)\b/);
    expect(source, name).not.toMatch(/document\.write/);
  }
});


test("credentials never appear in URL construction", async () => {
  const files = await readJavaScript();

  for (const [name, source] of files) {
    expect(source, name).not.toMatch(/[?&](?:refresh[_-]?token|password)=/i);
    expect(source, name).not.toMatch(/URLSearchParams\s*\([^)]*(?:token|password)/i);
  }
});


test("email column wider, code column fits time-only on one line", async () => {
  const css = await fs.readFile(path.join(STATIC_ROOT, "styles.css"), "utf8");
  const tail = css.slice(css.indexOf("2026-12-23: 邮箱栏宽一些"));
  // 邮箱栏宽一些: wider than the 1.6.16 narrowing (34vw/30vw, 180/150px)
  expect(tail).toMatch(
    /body\.has-bottom-nav \.account-email \{[^}]*width: 46vw !important/,
  );
  expect(tail).toMatch(
    /body\.has-bottom-nav \.account-email-link \{ max-width: 40vw !important; \}/,
  );
  expect(tail).toMatch(/\.account-email-link \{ max-width: 262px !important; \}/);
  // 验证码栏自适应: shrink-to-fit, time (HH:mm:ss, no date) one line
  expect(tail).toMatch(/\.account-code\s*\{[^}]*width:\s*1%\s*!important/);
  expect(tail).toMatch(/\.account-code\s*\{[^}]*min-width:\s*0\s*!important/);
  expect(tail).toMatch(
    /\.verification-code-time\s*\{[^}]*white-space:\s*nowrap\s*!important/,
  );
  expect(tail).toMatch(
    /\.verification-code-time\s*\{[^}]*user-select:\s*none/,
  );
  // 操作栏按钮: reliable taps
  expect(tail).toMatch(/\.account-actions \.table-action\s*\{[^}]*touch-action:\s*manipulation/);
});


test("hero shows usage help; Android actions hide toggle-bound", async () => {
  const html = await fs.readFile(path.join(STATIC_ROOT, "index.html"), "utf8");
  const css = await fs.readFile(path.join(STATIC_ROOT, "styles.css"), "utf8");

  expect(html).toContain("短按邮箱查看邮件");
  expect(html).toContain("长按邮箱复制前缀");
  expect(html).toContain("点旗子标记未完成/已完成");
  expect(html).toContain("未完成");
  expect(html).toContain("已完成");
  expect(html).not.toContain("长按邮箱标记");
  expect(html).toContain("点验证码复制");
  expect(html).toContain("勾选批量删除");
  // Android （has-bottom-nav) hides 标记绑定 button; PC keeps it.
  expect(css).toMatch(
    /body\.has-bottom-nav \.account-actions \[data-action="toggle-bound"\] \{ display: none; \}/,
  );
  // Android checkbox column visible for batch delete.
  expect(css).toMatch(
    /body\.has-bottom-nav td:nth-child\(1\) \{[^}]*display: table-cell/,
  );
});


test("Android header flag filters replace check-bound; PC keeps it", async () => {
  const html = await fs.readFile(path.join(STATIC_ROOT, "index.html"), "utf8");
  const css = await fs.readFile(path.join(STATIC_ROOT, "styles.css"), "utf8");
  expect(html).toContain('id="flag-filter-red"');
  expect(html).toContain('id="flag-filter-green"');
  expect(html).toContain('id="check-bound"');
  // Order in header: 一键刷新邮件, 检测绑定(PC), 红旗, 绿旗, 批量删除.
  const order = ["refresh-all-mail", "check-bound", "flag-filter-red",
    "flag-filter-green", "delete-selected"]
    .map((id) => html.indexOf(`id="${id}"`));
  expect(order).toEqual([...order].sort((a, b) => a - b));
  expect(css).toMatch(/body\.has-bottom-nav #check-bound \{ display: none; \}/);
  expect(css).toMatch(/\.flag-filter \{ display: none; \}/);
  expect(css).toMatch(/body\.has-bottom-nav \.flag-buttons \{[^}]*flex-direction: column/);
});

test("Android scan uses native bridge; errors are classified", async () => {
  const fs2 = await import("node:fs/promises");
  const app = await fs2.readFile(
    path.join(STATIC_ROOT, "js", "app.js"), "utf8");
  // Native bridge preferred on Android; web camera stays for PC.
  expect(app).toContain("AndroidScan");
  expect(app).toContain("__xmailScanResult");
  expect(app).toContain("__xmailScanError");
  expect(app).toContain("denied-permanent");
  expect(app).toContain("openSettings");
  expect(app).toContain("NotAllowedError");
  expect(app).toContain("NotFoundError");
  expect(app).toContain("相机权限被拒绝");
  expect(app).toContain("没有找到摄像头");
  // The old one-size-fits-all message is gone.
  expect(app).not.toContain("相机权限被拒绝或没有摄像头");
});

test("Android update dialog sits above floating nav; buttons stay visible", async () => {
  const css = await fs.readFile(path.join(STATIC_ROOT, "styles.css"), "utf8");
  const tail = css.slice(css.indexOf("更新弹窗太靠下被悬浮导航栏挡住"));
  expect(tail).toContain("--bottom-nav-clearance: calc(92px + env(safe-area-inset-bottom, 0px))");
  // Bottom sheet ends above capsule (64dp bar + 12dp margin + inset).
  expect(tail).toMatch(/body\.has-bottom-nav \.update-dialog \{[^}]*margin: auto auto var\(--bottom-nav-clearance\)/);
  expect(tail).toMatch(/body\.has-bottom-nav \.update-dialog \{[^}]*max-height: calc\(100dvh - var\(--bottom-nav-clearance\) - 16px\)/);
  // Notes scroll inside; action buttons pinned (flex none).
  expect(tail).toMatch(/body\.has-bottom-nav \.update-sheet \{[^}]*display: flex;[^}]*flex-direction: column/);
  expect(tail).toMatch(/body\.has-bottom-nav \.update-notes \{[^}]*overflow-y: auto;[^}]*min-height: 0/);
  expect(tail).toMatch(/\.update-sheet > :not\(\.update-notes\) \{ flex: 0 0 auto; \}/);
  // Other Android dialogs end above the capsule too; PC untouched
  // (all rules scoped to has-bottom-nav).
  expect(tail).toMatch(/body\.has-bottom-nav \.dialog-card \{[^}]*margin-bottom: var\(--bottom-nav-clearance\)/);
  expect(tail).toMatch(/body\.has-bottom-nav \.mail-dialog \{[^}]*margin: 16px auto var\(--bottom-nav-clearance\)/);
  expect(tail).not.toMatch(/^\.update-dialog \{/m);
});

test("row flags are bare glyphs, not buttons; marked fills the flag", async () => {
  const css = await fs.readFile(path.join(STATIC_ROOT, "styles.css"), "utf8");
  const tail = css.slice(css.indexOf("行内旗子不要按钮"));
  expect(tail).toMatch(/\.flag-button \{[^}]*border: 0;[^}]*background: transparent;/);
  expect(tail).toMatch(/\.flag-button\.flag-red\.is-marked \{ color: #d92d20; background: transparent;/);
  expect(tail).toMatch(/\.flag-button\.flag-green\.is-marked \{ color: #12805c; background: transparent;/);
  expect(tail).toMatch(/\.flag-button\.flag-red:not\(\.is-marked\) \{ color: rgb\(217 45 32 \/ 40%\);/);
  // Header filter buttons keep button styling (active fill remains).
  expect(css).toMatch(/flag-filter-red\.is-active \{\s*color: #fff; border-color: #d92d20; background: #d92d20;/);
});
