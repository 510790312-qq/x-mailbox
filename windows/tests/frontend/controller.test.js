// @vitest-environment jsdom

import fs from "node:fs/promises";

import { beforeEach, expect, test, vi } from "vitest";

import { bootstrap } from "../../mail_manager/static/js/app.js";


class FakeApi extends EventTarget {
  constructor() {
    super();
    this.setCsrfToken = vi.fn();
    this.clearCsrfToken = vi.fn();
    this.abortAll = vi.fn();
    this.accounts = [{
      id: 7,
      email: "user@example.com",
      bound: false,
      tokenValid: true,
      lastRefreshTime: "2026-12-17T01:00:00Z",
      verificationCode: "111111",
    }];
    this.get = vi.fn(async (path) => {
      if (path === "/svc/check-auth") {
        return { authenticated: true, csrfToken: "csrf-value" };
      }
      if (path === "/svc/accounts") {
        return this.accounts.map((account) => ({ ...account }));
      }
      throw new Error(`unexpected GET ${path}`);
    });
    this.post = vi.fn(async (path, body) => {
      if (path === "/svc/accounts/7/mail") {
        return [];
      }
      if (path === "/svc/accounts/7/refresh-mail") {
        return {
          id: 7,
          verificationCode: "482913",
          verificationCodeReceivedAt: "2026-12-17T01:38:00Z",
          lastRefreshTime: "2026-12-17T01:39:36Z",
          messageCount: 1,
          tokenValid: true,
          ...(body?.includeMessages ? { messages: [] } : {}),
        };
      }
      if (path === "/svc/accounts/7/verify-code") {
        return { code: "482913" };
      }
      if (path === "/svc/accounts/check-bound") {
        return [{ id: 7, bound: false }];
      }
      if (path === "/svc/accounts/delete-batch") {
        const ids = new Set(body.ids);
        this.accounts = this.accounts.filter((account) => !ids.has(account.id));
        return { deleted: body.ids.length };
      }
      if (path === "/svc/accounts/random-unbound") {
        return { id: 7, email: "user@example.com" };
      }
      throw new Error(`unexpected POST ${path}`);
    });
    this.patch = vi.fn(async (path, body) => {
      const id = Number(path.split("/").at(-1));
      const account = this.accounts.find((item) => item.id === id);
      if (account && typeof body?.bound === "boolean") {
        account.bound = body.bound;
        account.flag = body.bound ? "red" : "";
      }
      if (account && typeof body?.flag === "string") {
        account.flag = body.flag;
        account.bound = Boolean(body.flag);
      }
      if (account && typeof body?.pinned === "boolean") {
        account.pinned = body.pinned;
        account.pinnedAt = body.pinned ? "2026-07-13T08:00:00Z" : null;
      }
      return { ...account };
    });
    this.delete = vi.fn();
  }
}


async function mountPage(api = new FakeApi()) {
  const html = await fs.readFile("mail_manager/static/index.html", "utf8");
  const parsed = new DOMParser().parseFromString(html, "text/html");
  document.head.replaceChildren(...parsed.head.childNodes);
  document.body.replaceChildren(...parsed.body.childNodes);
  document.body.setAttribute("data-app-root", "");
  bootstrap(document, api);
  return api;
}


async function loadPage(api = new FakeApi()) {
  await mountPage(api);
  await vi.waitFor(() => {
    expect(document.querySelector(".account-email")?.textContent).toBeTruthy();
  });
  return api;
}


beforeEach(() => {
  vi.useRealTimers();
  document.head.replaceChildren();
  document.body.replaceChildren();
});


test("mailbox controls use the exact account-id API contracts", async () => {
  const api = await loadPage();

  document.querySelector('[data-action="mail"]').click();
  await vi.waitFor(() => {
    expect(api.post).toHaveBeenCalledWith("/svc/accounts/7/refresh-mail", {
      includeMessages: true,
    });
  });

  document.querySelector('[data-folder="junkemail"]').click();
  await vi.waitFor(() => {
    expect(api.post).toHaveBeenCalledWith("/svc/accounts/7/mail", {
      folder: "junkemail",
      limit: 100,
    });
  });

  document.querySelector("#mail-keyword").value = "OpenAI";
  document.querySelector("#verify-code").click();
  await vi.waitFor(() => {
    expect(api.post).toHaveBeenCalledWith("/svc/accounts/7/verify-code", {
      keyword: "OpenAI",
      maxResults: 100,
    });
    expect(document.querySelector('[data-action="copy-code"]')?.textContent)
      .toBe("482913");
  });
});


test("bound check and random lookup submit only account metadata", async () => {
  const api = await loadPage();
  const checkbox = document.querySelector(".account-select");
  checkbox.checked = true;
  checkbox.dispatchEvent(new Event("change", { bubbles: true }));

  document.querySelector("#check-bound").click();
  document.querySelector("#random-unbound").click();

  await vi.waitFor(() => {
    expect(api.post).toHaveBeenCalledWith("/svc/accounts/check-bound", { ids: [7] });
    expect(api.post).toHaveBeenCalledWith("/svc/accounts/random-unbound", {});
  });
});


test("refresh-mail action updates the code column and code click copies it", async () => {
  const api = await loadPage();
  const writeText = vi.fn(async () => {});
  Object.defineProperty(window.navigator, "clipboard", {
    configurable: true,
    value: { writeText },
  });

  expect(document.querySelector('[data-action="copy-code"]')?.textContent)
    .toBe("111111");
  document.querySelector('[data-action="refresh-mail"]').click();

  await vi.waitFor(() => {
    expect(api.post).toHaveBeenCalledWith("/svc/accounts/7/refresh-mail", {});
    expect(document.querySelector('[data-action="copy-code"]')?.textContent)
      .toBe("482913");
    expect(document.querySelector(".verification-code-time")?.textContent)
      .toMatch(/^收到：\d{2}:38:00$/);
  });

  document.querySelector('[data-action="copy-code"]').click();
  await vi.waitFor(() => {
    expect(writeText).toHaveBeenCalledWith("482913");
    expect(document.querySelector("#app-status").textContent)
      .toContain("验证码已复制：482913");
  });
});


test("copy button beside email copies the email address", async () => {
  const api = await loadPage();
  const writeText = vi.fn(async () => {});
  Object.defineProperty(window.navigator, "clipboard", {
    configurable: true,
    value: { writeText },
  });

  document.querySelector('[data-action="copy-email"]').click();

  await vi.waitFor(() => {
    expect(writeText).toHaveBeenCalledWith("user@example.com");
    expect(document.querySelector("#app-status").textContent)
      .toContain("邮箱已复制：user@example.com");
  });
  expect(api.post).not.toHaveBeenCalledWith(
    "/svc/accounts/7/refresh-mail",
    expect.anything(),
  );
  expect(document.querySelector("#mail-dialog").hasAttribute("open")).toBe(false);
});


test("provider buttons in total card filter accounts by mailbox type", async () => {
  const api = new FakeApi();
  api.accounts = [
    "a@outlook.com", "b@hotmail.com", "c@163.com", "d@126.com",
    "e@yeah.net", "f@188.com", "g@vip.163.com", "h@gmail.com",
    "i@qq.com", "j@foxmail.com",
  ].map((email, index) => ({
    id: index + 1, email, bound: false, tokenValid: true,
  }));
  await loadPage(api);
  const emails = () => [...document.querySelectorAll(".account-email-link")]
    .map((node) => node.textContent);
  const button = (key) => document.querySelector(
    `[data-provider-filter="${key}"]`,
  );
  expect(emails()).toHaveLength(10);
  expect(button("outlook").textContent).toContain("Outlook 2");
  expect(button("qq").textContent).toContain("QQ 2");
  expect(button("163").textContent).toContain("163 1");
  expect(button("vip").textContent).toContain("vip邮箱 1");

  button("163").click();
  expect(emails()).toEqual(["c@163.com"]);
  expect(button("163").getAttribute("aria-pressed")).toBe("true");
  expect(document.querySelector("#email-page-count").textContent)
    .toContain("本页 1 个");
  expect(document.querySelector("#app-status").textContent)
    .toContain("只显示 163 邮箱（1 个）");

  button("vip").click();
  expect(emails()).toEqual(["g@vip.163.com"]);

  button("vip").click();
  expect(emails()).toHaveLength(10);

  button("outlook").click();
  expect(emails()).toEqual(["a@outlook.com", "b@hotmail.com"]);

  button("qq").click();
  expect(emails()).toEqual(["i@qq.com", "j@foxmail.com"]);
  expect(button("qq").getAttribute("aria-pressed")).toBe("true");
  expect(document.querySelector("#app-status").textContent)
    .toContain("只显示 QQ 邮箱（2 个）");

  const showAll = document.querySelector("#show-all-accounts");
  expect(showAll.textContent).toContain("显示全部 10");
  expect(showAll.getAttribute("aria-pressed")).toBe("false");
  showAll.click();
  expect(emails()).toHaveLength(10);
  expect(button("outlook").getAttribute("aria-pressed")).toBe("false");
  expect(showAll.getAttribute("aria-pressed")).toBe("true");
  expect(document.querySelector("#app-status").textContent)
    .toContain("已显示全部账号");
});


test("one-click refresh sits before bound check and refreshes all accounts", async () => {
  const api = await loadPage();
  const refreshAll = document.querySelector("#refresh-all-mail");
  const checkBound = document.querySelector("#check-bound");
  expect(refreshAll.textContent).toBe("一键刷新邮件");
  expect(
    refreshAll.compareDocumentPosition(checkBound)
      & Node.DOCUMENT_POSITION_FOLLOWING,
  ).toBeTruthy();

  refreshAll.click();

  await vi.waitFor(() => {
    expect(api.post).toHaveBeenCalledWith("/svc/accounts/7/refresh-mail", {});
    expect(document.querySelector("#app-status").textContent)
      .toContain("一键刷新完成：成功 1 个，失败 0 个，获取到验证码 1 个");
    expect(document.querySelector('[data-action="copy-code"]')?.textContent)
      .toBe("482913");
  });
});


test("account list defaults to 100 per page and header shows page count", async () => {
  const api = new FakeApi();
  api.accounts = Array.from({ length: 105 }, (_, index) => ({
    id: index + 1,
    email: `user${index + 1}@example.com`,
    bound: false,
    tokenValid: true,
  }));
  await loadPage(api);

  expect(document.querySelector("#page-size").value).toBe("100");
  expect(document.querySelectorAll("#account-rows tr")).toHaveLength(100);
  expect(document.querySelector("#email-page-count").textContent)
    .toBe("（本页 100 个）");
  const headers = [...document.querySelectorAll("thead th")]
    .map((header) => header.textContent.trim());
  expect(headers[1]).toContain("邮箱");
  expect(headers[1]).toContain("本页 100 个");
  expect(headers).not.toContain("最新刷新");

  document.querySelector("#next-page").click();
  expect(document.querySelectorAll("#account-rows tr")).toHaveLength(5);
  expect(document.querySelector("#email-page-count").textContent)
    .toBe("（本页 5 个）");
});


test("bound emails are red and bound stat toggles bound-only list", async () => {
  const api = new FakeApi();
  api.accounts = [
    { id: 7, email: "bound@example.com", bound: true, tokenValid: true },
    { id: 8, email: "free@example.com", bound: false, tokenValid: true },
  ];
  await loadPage(api);

  const emailLinks = () => [...document.querySelectorAll(".account-email-link")];
  expect(emailLinks().map((link) => link.textContent))
    .toEqual(["bound@example.com", "free@example.com"]);
  expect(emailLinks()[0].classList.contains("is-bound")).toBe(true);
  expect(emailLinks()[1].classList.contains("is-bound")).toBe(false);

  document.querySelector("#bound-stat-card").click();
  expect(emailLinks().map((link) => link.textContent)).toEqual(["bound@example.com"]);
  expect(document.querySelector("#bound-stat-card").getAttribute("aria-pressed"))
    .toBe("true");
  expect(document.querySelector("#bound-filter-hint").textContent)
    .toContain("正在只看已绑定");

  document.querySelector("#bound-stat-card").click();
  expect(emailLinks()).toHaveLength(2);

  const toggleButtons = document.querySelectorAll('[data-action="toggle-bound"]');
  toggleButtons[1].click();
  await vi.waitFor(() => {
    expect(api.patch).toHaveBeenCalledWith("/svc/accounts/8", { bound: true });
    expect(emailLinks()[1].classList.contains("is-bound")).toBe(true);
    expect(document.querySelector("#bound-stat").textContent).toBe("2");
  });
});


test("invalid stat card deletes all invalid-token accounts after confirmation", async () => {
  const api = new FakeApi();
  api.accounts = [
    { id: 7, email: "valid@example.com", bound: false, tokenValid: true },
    { id: 8, email: "invalid-one@example.com", bound: false, tokenValid: false },
    { id: 9, email: "invalid-two@example.com", bound: true, tokenValid: false },
  ];
  await loadPage(api);
  const confirm = vi.fn(() => false);
  globalThis.confirm = confirm;

  const button = document.querySelector("#delete-invalid");
  expect(button.textContent).toBe("一键删除失效令牌");
  expect(button.disabled).toBe(false);
  button.click();
  expect(confirm).toHaveBeenCalledWith(expect.stringContaining("2 个令牌失效账号"));
  expect(api.post).not.toHaveBeenCalledWith(
    "/svc/accounts/delete-batch",
    expect.anything(),
  );

  confirm.mockReturnValue(true);
  button.click();
  await vi.waitFor(() => {
    expect(api.post).toHaveBeenCalledWith("/svc/accounts/delete-batch", {
      ids: [8, 9],
    });
    expect([...document.querySelectorAll(".account-email-link")]
      .map((link) => link.textContent)).toEqual(["valid@example.com"]);
    expect(document.querySelector("#invalid-stat").textContent).toBe("0");
    expect(button.disabled).toBe(true);
    expect(document.querySelector("#app-status").textContent)
      .toContain("已一键删除 2 个令牌失效账号");
  });
});


test("a stale mailbox response cannot replace the newly selected folder", async () => {
  const api = await loadPage();
  let resolveInbox;
  let resolveJunk;
  api.post.mockImplementation((path) => new Promise((resolve) => {
    if (path === "/svc/accounts/7/refresh-mail") {
      resolveInbox = resolve;
    } else {
      resolveJunk = resolve;
    }
  }));

  document.querySelector('[data-action="mail"]').click();
  await vi.waitFor(() => expect(resolveInbox).toBeTypeOf("function"));
  document.querySelector('[data-folder="junkemail"]').click();
  await vi.waitFor(() => expect(resolveJunk).toBeTypeOf("function"));

  resolveJunk([{ id: "junk", subject: "Junk result", sender: "j@example.com", date: "now" }]);
  await vi.waitFor(() => expect(document.querySelector(".mail-subject")?.textContent).toBe("Junk result"));
  resolveInbox({
    id: 7,
    verificationCode: "999999",
    lastRefreshTime: "2026-12-17T01:39:36Z",
    tokenValid: true,
    messages: [{ id: "inbox", subject: "Stale inbox", sender: "i@example.com", date: "before" }],
  });
  await Promise.resolve();
  await Promise.resolve();

  expect(document.querySelector(".mail-subject")?.textContent).toBe("Junk result");
});


test("an oversized import file is rejected before file.text is called", async () => {
  const api = await loadPage();
  const readText = vi.fn();
  Object.defineProperty(document.querySelector("#import-file"), "files", {
    configurable: true,
    value: [{ size: (2 * 1024 * 1024) + 1, text: readText }],
  });

  document.querySelector("#import-form").dispatchEvent(new Event("submit", {
    bubbles: true,
    cancelable: true,
  }));
  await Promise.resolve();

  expect(readText).not.toHaveBeenCalled();
  expect(document.querySelector("#app-status").textContent).toMatch(/2 MiB/);
  expect(api.post).not.toHaveBeenCalledWith("/svc/accounts/import", expect.anything());
});


test("logout prevents a deferred mail refresh from restoring account DOM", async () => {
  const api = await loadPage();
  let resolveRefresh;
  api.post.mockImplementation((path) => {
    if (path === "/svc/accounts/7/refresh-mail") {
      return new Promise((resolve) => { resolveRefresh = resolve; });
    }
    if (path === "/svc/logout") {
      return Promise.resolve({ authenticated: false });
    }
    throw new Error(`unexpected POST ${path}`);
  });

  document.querySelector('[data-action="refresh-mail"]').click();
  await vi.waitFor(() => expect(resolveRefresh).toBeTypeOf("function"));
  document.querySelector("#logout-button").click();
  resolveRefresh({
    id: 7,
    verificationCode: "999999",
    lastRefreshTime: "2026-12-17T01:39:36Z",
    tokenValid: true,
  });
  await Promise.resolve();
  await Promise.resolve();

  expect(api.abortAll).toHaveBeenCalled();
  expect(document.querySelector('[data-action="copy-code"]')).toBeNull();
  expect(document.querySelector("#dashboard").hidden).toBe(true);
});


test("logout prevents deferred mail from rendering after session cleanup", async () => {
  const api = await loadPage();
  let resolveMail;
  api.post.mockImplementation((path) => {
    if (path === "/svc/accounts/7/refresh-mail") {
      return new Promise((resolve) => { resolveMail = resolve; });
    }
    if (path === "/svc/logout") {
      return Promise.resolve({ authenticated: false });
    }
    throw new Error(`unexpected POST ${path}`);
  });

  document.querySelector('[data-action="mail"]').click();
  await vi.waitFor(() => expect(resolveMail).toBeTypeOf("function"));
  document.querySelector("#logout-button").click();
  resolveMail({
    id: 7,
    verificationCode: "999999",
    lastRefreshTime: "2026-12-17T01:39:36Z",
    tokenValid: true,
    messages: [{ id: "late", subject: "Late mail", sender: "x@example.com", date: "now" }],
  });
  await Promise.resolve();
  await Promise.resolve();

  expect(document.querySelector(".mail-subject")).toBeNull();
  expect(document.querySelector("#mail-dialog").hasAttribute("open")).toBe(false);
});


test("closing the mail dialog invalidates a deferred verification code", async () => {
  const api = await loadPage();
  document.querySelector('[data-action="mail"]').click();
  await vi.waitFor(() => {
    expect(api.post).toHaveBeenCalledWith("/svc/accounts/7/refresh-mail", {
      includeMessages: true,
    });
  });
  let resolveCode;
  api.post.mockImplementation((path) => {
    if (path === "/svc/accounts/7/verify-code") {
      return new Promise((resolve) => { resolveCode = resolve; });
    }
    throw new Error(`unexpected POST ${path}`);
  });

  document.querySelector("#verify-code").click();
  await vi.waitFor(() => expect(resolveCode).toBeTypeOf("function"));
  document.querySelector('[data-close-dialog="#mail-dialog"]').click();
  resolveCode({ code: "999999" });
  await Promise.resolve();
  await Promise.resolve();

  expect(document.querySelector("#app-status").textContent).not.toContain("999999");
});


test.each([
  { startupAuth: { authenticated: false }, label: "signed-out" },
  {
    startupAuth: { authenticated: true, csrfToken: "stale-startup-csrf" },
    label: "signed-in",
  },
])("a late $label startup check cannot override a successful login", async ({ startupAuth }) => {
  const api = new FakeApi();
  let resolveStartup;
  api.get.mockImplementation((path) => {
    if (path === "/svc/check-auth") {
      return new Promise((resolve) => { resolveStartup = resolve; });
    }
    if (path === "/svc/accounts") {
      return Promise.resolve([]);
    }
    throw new Error(`unexpected GET ${path}`);
  });
  api.post.mockImplementation((path) => {
    if (path === "/svc/login") {
      return Promise.resolve({ authenticated: true, csrfToken: "fresh-login-csrf" });
    }
    throw new Error(`unexpected POST ${path}`);
  });
  await mountPage(api);
  document.querySelector("#login-password").value = "correct password";

  document.querySelector("#login-form").dispatchEvent(new Event("submit", {
    bubbles: true,
    cancelable: true,
  }));
  await vi.waitFor(() => {
    expect(api.setCsrfToken).toHaveBeenCalledWith("fresh-login-csrf");
    expect(document.querySelector("#dashboard").hidden).toBe(false);
  });

  resolveStartup(startupAuth);
  await Promise.resolve();
  await Promise.resolve();

  expect(document.querySelector("#dashboard").hidden).toBe(false);
  expect(api.setCsrfToken).not.toHaveBeenCalledWith("stale-startup-csrf");
  expect(api.setCsrfToken).toHaveBeenLastCalledWith("fresh-login-csrf");
});


test.each(["success", "failure"])(
  "login waits for a pending logout after logout %s",
  async (outcome) => {
    const api = await loadPage();
    let settleLogout;
    const logout = new Promise((resolve, reject) => {
      settleLogout = outcome === "success" ? resolve : reject;
    });
    api.post.mockImplementation((path) => {
      if (path === "/svc/logout") {
        return logout;
      }
      if (path === "/svc/login") {
        return Promise.resolve({ authenticated: true, csrfToken: "new-session-csrf" });
      }
      throw new Error(`unexpected POST ${path}`);
    });

    document.querySelector("#logout-button").click();
    expect(document.querySelector("#dashboard").hidden).toBe(true);
    document.querySelector("#login-password").value = "correct password";
    document.querySelector("#login-form").dispatchEvent(new Event("submit", {
      bubbles: true,
      cancelable: true,
    }));
    await Promise.resolve();

    expect(api.post.mock.calls.map(([path]) => path)).toEqual(["/svc/logout"]);

    settleLogout(outcome === "success" ? { authenticated: false } : new Error("logout failed"));
    await vi.waitFor(() => {
      expect(api.post).toHaveBeenCalledWith(
        "/svc/login",
        { password: "correct password" },
        { notifyUnauthorized: false },
      );
      expect(api.setCsrfToken).toHaveBeenCalledWith("new-session-csrf");
    });
  },
);


test("a late startup check rejection cannot hide a successful login", async () => {
  const api = new FakeApi();
  let rejectStartup;
  api.get.mockImplementation((path) => {
    if (path === "/svc/check-auth") {
      return new Promise((_resolve, reject) => { rejectStartup = reject; });
    }
    if (path === "/svc/accounts") {
      return Promise.resolve([]);
    }
    throw new Error(`unexpected GET ${path}`);
  });
  api.post.mockImplementation((path) => {
    if (path === "/svc/login") {
      return Promise.resolve({ authenticated: true, csrfToken: "fresh-login-csrf" });
    }
    throw new Error(`unexpected POST ${path}`);
  });
  await mountPage(api);
  document.querySelector("#login-password").value = "correct password";
  document.querySelector("#login-form").dispatchEvent(new Event("submit", {
    bubbles: true,
    cancelable: true,
  }));
  await vi.waitFor(() => {
    expect(document.querySelector("#dashboard").hidden).toBe(false);
  });

  rejectStartup(new Error("startup timeout"));
  await Promise.resolve();
  await Promise.resolve();

  expect(document.querySelector("#dashboard").hidden).toBe(false);
  expect(document.querySelector("#app-status").textContent).not.toContain("startup timeout");
  expect(api.setCsrfToken).toHaveBeenLastCalledWith("fresh-login-csrf");
});


test("a second login submit cannot start while the first login is pending", async () => {
  const api = new FakeApi();
  let resolveLogin;
  api.get.mockImplementation((path) => {
    if (path === "/svc/check-auth") {
      return Promise.resolve({ authenticated: false });
    }
    if (path === "/svc/accounts") {
      return Promise.resolve([]);
    }
    throw new Error(`unexpected GET ${path}`);
  });
  api.post.mockImplementation((path) => {
    if (path === "/svc/login") {
      return new Promise((resolve) => { resolveLogin = resolve; });
    }
    throw new Error(`unexpected POST ${path}`);
  });
  await mountPage(api);
  const form = document.querySelector("#login-form");
  document.querySelector("#login-password").value = "correct password";

  form.dispatchEvent(new Event("submit", { bubbles: true, cancelable: true }));
  await vi.waitFor(() => expect(resolveLogin).toBeTypeOf("function"));
  form.dispatchEvent(new Event("submit", { bubbles: true, cancelable: true }));
  await Promise.resolve();

  expect(api.post.mock.calls.filter(([path]) => path === "/svc/login")).toHaveLength(1);
  resolveLogin({ authenticated: true, csrfToken: "single-login-csrf" });
  await vi.waitFor(() => {
    expect(api.setCsrfToken).toHaveBeenCalledWith("single-login-csrf");
  });
  expect(api.post.mock.calls.filter(([path]) => path === "/svc/login")).toHaveLength(1);
  expect(api.setCsrfToken).toHaveBeenLastCalledWith("single-login-csrf");
});


test("invalid login credentials remain a local form error", async () => {
  const api = new FakeApi();
  api.get.mockImplementation((path) => {
    if (path === "/svc/check-auth") {
      return Promise.resolve({ authenticated: false });
    }
    throw new Error(`unexpected GET ${path}`);
  });
  api.post.mockRejectedValue(new Error("invalid credentials"));
  await mountPage(api);
  document.querySelector("#login-password").value = "wrong password";

  document.querySelector("#login-form").dispatchEvent(new Event("submit", {
    bubbles: true,
    cancelable: true,
  }));
  await vi.waitFor(() => {
    expect(document.querySelector("#app-status").textContent).toBe("invalid credentials");
  });

  expect(api.post).toHaveBeenCalledWith(
    "/svc/login",
    { password: "wrong password" },
    { notifyUnauthorized: false },
  );
  expect(api.abortAll).not.toHaveBeenCalled();
  expect(document.querySelector("#login-view").hidden).toBe(false);
});


function pointerEvent(type) {
  const event = new Event(type, { bubbles: true });
  event.clientX = 10;
  event.clientY = 10;
  return event;
}


test("refresh tap after a long-press copy is not swallowed", async () => {
  const api = await loadPage();
  const copied = [];
  globalThis.AndroidClipboard = {
    copy: (text) => { copied.push(text); return true; },
  };
  try {
    // Long-press the email: copies the prefix, marks nothing.
    document.querySelector('[data-action="mail"]')
      .dispatchEvent(pointerEvent("pointerdown"));
    await vi.waitFor(() => {
      expect(copied).toEqual(["user"]);
    }, { timeout: 2000 });
    expect(api.patch).not.toHaveBeenCalled();
    expect(document.querySelector("#app-status").textContent)
      .toContain("邮箱前缀已复制：user");
    // Finger lifts off the row, so no click reaches the rows and the
    // long-press suppression must not eat the next tap instead.
    document.dispatchEvent(pointerEvent("pointerup"));

    document.querySelector('[data-action="refresh-mail"]').click();
    await vi.waitFor(() => {
      expect(api.post).toHaveBeenCalledWith("/svc/accounts/7/refresh-mail", {});
    });
  } finally {
    delete globalThis.AndroidClipboard;
  }
});


test("re-render during a press does not replace the pressed refresh button", async () => {
  const api = await loadPage();
  const refresh = document.querySelector('[data-action="refresh-mail"]');

  refresh.dispatchEvent(pointerEvent("pointerdown"));
  const checkbox = document.querySelector(".account-select");
  checkbox.checked = true;
  checkbox.dispatchEvent(new Event("change", { bubbles: true }));
  expect(document.querySelector('[data-action="refresh-mail"]')).toBe(refresh);

  document.dispatchEvent(pointerEvent("pointerup"));
  refresh.click();
  await vi.waitFor(() => {
    expect(api.post).toHaveBeenCalledWith("/svc/accounts/7/refresh-mail", {});
  });
});

test("long-press copies prefix with jitter, short press does not, release click swallowed", async () => {
  const api = await loadPage();
  const mail = document.querySelector('[data-action="mail"]');
  const copied = [];
  globalThis.AndroidClipboard = {
    copy: (text) => { copied.push(text); return true; },
  };
  try {
    // Short press: no copy, no mark.
    mail.dispatchEvent(pointerEvent("pointerdown"));
    document.dispatchEvent(pointerEvent("pointerup"));
    await new Promise((resolve) => setTimeout(resolve, 600));
    expect(copied).toEqual([]);
    expect(api.patch).not.toHaveBeenCalled();

    // Long press with 18px fingertip jitter: copies prefix only.
    mail.dispatchEvent(pointerEvent("pointerdown"));
    const move = pointerEvent("pointermove");
    move.clientX = 28;
    move.clientY = 16;
    mail.dispatchEvent(move);
    await vi.waitFor(() => {
      expect(copied).toEqual(["user"]);
    }, { timeout: 2000 });
    expect(api.patch).not.toHaveBeenCalled();
    expect(document.querySelector('[data-action="mail"]')
      .classList.contains("is-bound")).toBe(false);
    document.dispatchEvent(pointerEvent("pointerup"));

    // The release click is swallowed (mail does not open)...
    const refreshCalls = () => api.post.mock.calls
      .filter(([path]) => path === "/svc/accounts/7/refresh-mail").length;
    const before = refreshCalls();
    document.querySelector('[data-action="mail"]').click();
    await new Promise((resolve) => setTimeout(resolve, 100));
    expect(refreshCalls()).toBe(before);

    // ...but the next genuine tap works.
    document.querySelector('[data-action="mail"]').click();
    await vi.waitFor(() => {
      expect(refreshCalls()).toBeGreaterThan(before);
    });
  } finally {
    delete globalThis.AndroidClipboard;
  }
});

test("flag buttons mark red/green, toggle off, header filters by flag", async () => {
  const api = new FakeApi();
  api.accounts = [
    { id: 7, email: "red@example.com", bound: true, flag: "red",
      tokenValid: true, verificationCode: "111111" },
    { id: 8, email: "green@example.com", bound: true, flag: "green",
      tokenValid: true, verificationCode: "222222" },
    { id: 9, email: "plain@example.com", bound: false, flag: "",
      tokenValid: true, verificationCode: "333333" },
  ];
  await loadPage(api);
  const emails = () => [...document.querySelectorAll(".account-email-link")]
    .map((node) => node.textContent);
  expect(emails()).toHaveLength(3);
  // 已绑定 count = red + green.
  expect(document.querySelector("#bound-stat").textContent).toBe("2");

  // Header 红旗: only red; click again: all.
  document.querySelector("#flag-filter-red").click();
  expect(emails()).toEqual(["red@example.com"]);
  expect(document.querySelector("#flag-filter-red")
    .classList.contains("is-active")).toBe(true);
  document.querySelector("#flag-filter-red").click();
  expect(emails()).toHaveLength(3);

  // Header 绿旗: only green.
  document.querySelector("#flag-filter-green").click();
  expect(emails()).toEqual(["green@example.com"]);
  document.querySelector("#flag-filter-green").click();
  expect(emails()).toHaveLength(3);

  // Row green flag on plain account marks green; same flag toggles off.
  const plainRow = [...document.querySelectorAll("#account-rows tr")]
    .find((row) => row.textContent.includes("plain@example.com"));
  plainRow.querySelector('[data-action="flag-green"]').click();
  await vi.waitFor(() => {
    expect(api.patch).toHaveBeenCalledWith("/svc/accounts/9", { flag: "green" });
  });
  await vi.waitFor(() => {
    expect(document.querySelector("#bound-stat").textContent).toBe("3");
  });
  const markedRow = [...document.querySelectorAll("#account-rows tr")]
    .find((row) => row.textContent.includes("plain@example.com"));
  expect(markedRow.querySelector(".account-email-link")
    .classList.contains("is-flag-green")).toBe(true);
  markedRow.querySelector('[data-action="flag-green"]').click();
  await vi.waitFor(() => {
    expect(api.patch).toHaveBeenCalledWith("/svc/accounts/9", { flag: "" });
  });
});

test("clicking mail-view top email copies only the prefix", async () => {
  await loadPage();
  document.querySelector('[data-action="mail"]').click();
  await vi.waitFor(() => {
    expect(document.querySelector("#mail-account").textContent)
      .toBe("user@example.com");
  });
  const copied = [];
  globalThis.AndroidClipboard = {
    copy: (text) => { copied.push(text); return true; },
  };
  try {
    document.querySelector("#mail-account").click();
    await vi.waitFor(() => {
      expect(copied).toEqual(["user"]);
    });
    expect(document.querySelector("#app-status").textContent)
      .toContain("邮箱前缀已复制：user");
  } finally {
    delete globalThis.AndroidClipboard;
  }
});

test("pin button pins account to top and toggles off", async () => {
  const api = new FakeApi();
  api.accounts = [
    { id: 7, email: "first@example.com", bound: false, flag: "",
      tokenValid: true },
    { id: 8, email: "second@example.com", bound: false, flag: "",
      tokenValid: true },
    { id: 9, email: "third@qq.com", bound: false, flag: "",
      tokenValid: true },
  ];
  await loadPage(api);
  const emails = () => [...document.querySelectorAll(".account-email-link")]
    .map((node) => node.textContent);
  expect(emails()).toEqual([
    "first@example.com", "second@example.com", "third@qq.com",
  ]);

  const thirdRow = [...document.querySelectorAll("#account-rows tr")]
    .find((row) => row.textContent.includes("third@qq.com"));
  const pin = thirdRow.querySelector('[data-action="toggle-pin"]');
  expect(pin.classList.contains("is-pinned")).toBe(false);
  pin.click();
  await vi.waitFor(() => {
    expect(api.patch).toHaveBeenCalledWith(
      "/svc/accounts/9", { pinned: true },
    );
  });
  await vi.waitFor(() => {
    expect(emails()[0]).toBe("third@qq.com");
  });
  const pinnedRow = [...document.querySelectorAll("#account-rows tr")]
    .find((row) => row.textContent.includes("third@qq.com"));
  expect(pinnedRow.querySelector('[data-action="toggle-pin"]')
    .classList.contains("is-pinned")).toBe(true);
  // Pin click must not open the mail dialog.
  expect(document.querySelector("#mail-dialog").hasAttribute("open"))
    .toBe(false);

  pinnedRow.querySelector('[data-action="toggle-pin"]').click();
  await vi.waitFor(() => {
    expect(api.patch).toHaveBeenCalledWith(
      "/svc/accounts/9", { pinned: false },
    );
  });
  await vi.waitFor(() => {
    expect(emails()).toEqual([
      "first@example.com", "second@example.com", "third@qq.com",
    ]);
  });
});


test("pinned reorder: clicking second row opens that account's own mail, failure clears stale mail", async () => {
  const api = new FakeApi();
  api.accounts = [
    {
      id: 7, email: "first@example.com", bound: false, tokenValid: true,
      lastRefreshTime: null, verificationCode: null,
    },
    {
      id: 8, email: "pinned@qq.com", bound: false, tokenValid: true,
      lastRefreshTime: null, verificationCode: null,
      pinned: true, pinnedAt: "2026-12-25T00:00:00Z",
    },
  ];
  api.post = vi.fn(async (path, body) => {
    const match = path.match(/^\/svc\/accounts\/(\d+)\/refresh-mail$/);
    if (match) {
      const id = Number(match[1]);
      return {
        id, verificationCode: null, verificationCodeReceivedAt: null,
        verificationCodeSender: null, lastRefreshTime: null,
        tokenValid: true,
        messages: [{
          id: `m${id}`, subject: `mail-of-${id}`,
          sender: "sender@example.com", date: "2026-12-25T00:00:00Z",
          bodyPreview: "hi", html: "<p>hi</p>",
        }],
      };
    }
    throw new Error(`unexpected POST ${path}`);
  });
  await loadPage(api);

  // Pinned account (8) renders first; second row is account 7.
  const mailButtons = [...document.querySelectorAll('[data-action="mail"]')];
  expect(mailButtons.map((b) => b.dataset.accountId)).toEqual(["8", "7"]);
  mailButtons[1].click();
  await vi.waitFor(() => {
    expect(document.querySelector(".mail-subject")?.textContent)
      .toBe("mail-of-7");
  });
  expect(api.post).toHaveBeenCalledWith("/svc/accounts/7/refresh-mail", {
    includeMessages: true,
  });
  expect(document.querySelector("#mail-account").textContent)
    .toBe("first@example.com");
  expect(document.querySelector('[data-folder="inbox"]')
    .classList.contains("is-active-folder")).toBe(true);

  // Next open fails: previous account's mail must not stay on screen,
  // and the error must show inside the dialog, not a blank list.
  document.querySelector('[data-close-dialog="#mail-dialog"]').click();
  api.post = vi.fn(async () => {
    throw new Error("QQ邮箱收件失败：请确认已开启IMAP并使用16位授权码");
  });
  document.querySelectorAll('[data-action="mail"]')[0].click();
  await vi.waitFor(() => {
    expect(document.querySelector("#mail-list").textContent)
      .toContain("邮件载入失败");
  });
  expect(document.querySelector("#mail-list").textContent)
    .toContain("16位授权码");
  expect(document.querySelector("#mail-list").textContent)
    .not.toContain("mail-of-7");
});


test("opening an empty mailbox shows an explicit empty state", async () => {
  const api = await loadPage();
  document.querySelector('[data-action="mail"]').click();
  await vi.waitFor(() => {
    expect(document.querySelector("#mail-list").textContent)
      .toContain("该文件夹暂无邮件");
  });
});
