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


test("verification code column fits received time on one line", async () => {
  const css = await fs.readFile(path.join(STATIC_ROOT, "styles.css"), "utf8");
  const tail = css.slice(css.indexOf("1.6.17: 验证码栏自适应"));
  expect(tail).toMatch(/\.account-code\s*\{[^}]*width:\s*auto\s*!important/);
  expect(tail).toMatch(/\.account-code\s*\{[^}]*min-width:\s*138px\s*!important/);
  expect(tail).toMatch(
    /body\.has-bottom-nav \.account-code\s*\{[^}]*min-width:\s*132px\s*!important/,
  );
  expect(tail).toMatch(
    /\.verification-code-time\s*\{[^}]*white-space:\s*nowrap\s*!important/,
  );
  // 邮箱栏 stays narrow (1.6.16 rule retained)
  expect(css).toMatch(/body\.has-bottom-nav \.account-email-link \{ max-width: 30vw !important; \}/);
});
