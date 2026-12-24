import { expect, test, vi } from "vitest";

import {
  checkBound,
  checkForUpdate,
  filterAccounts,
  isAndroidApp,
  deleteAccount,
  deleteAccounts,
  importAccounts,
  loadAccounts,
  parseImportText,
  updateBound,
} from "../../mail_manager/static/js/app.js";
import { createState } from "../../mail_manager/static/js/state.js";


test("legacy four-field lines are parsed entirely in memory", () => {
  const parsed = parseImportText([
    "a@example.com----mail-a----client-a----refresh-a",
    "b@example.com----mail-b----client-b----refresh-b",
  ].join("\n"));

  expect(parsed).toEqual([
    {
      email: "a@example.com",
      password: "mail-a",
      clientId: "client-a",
      refreshToken: "refresh-a",
    },
    {
      email: "b@example.com",
      password: "mail-b",
      clientId: "client-b",
      refreshToken: "refresh-b",
    },
  ]);
});


test("JSONL imports preserve the server credential contract", () => {
  const parsed = parseImportText(JSON.stringify({
    email: "a@example.com",
    password: "mail-a",
    clientId: "client-a",
    refreshToken: "refresh-a",
  }));

  expect(parsed[0].refreshToken).toBe("refresh-a");
});


test("malformed import lines fail before an API request", () => {
  expect(() => parseImportText("only----three----fields")).toThrow(/第 1 行/);
  expect(() => parseImportText(" ")).toThrow(/没有可导入/);
});


test("failed delete leaves the account state unchanged", async () => {
  const state = createState([{ id: 7, email: "u@example.com" }]);
  const api = { delete: vi.fn().mockRejectedValue(new Error("failed")) };

  await expect(deleteAccount({ api, state, id: 7 })).rejects.toThrow("failed");

  expect(state.accounts.map((item) => item.id)).toEqual([7]);
});


test("successful delete reloads authoritative metadata", async () => {
  const state = createState([{ id: 7, email: "u@example.com" }]);
  const api = {
    delete: vi.fn().mockResolvedValue({ deleted: true }),
    get: vi.fn().mockResolvedValue([{ id: 8, email: "next@example.com" }]),
  };

  await deleteAccount({ api, state, id: 7 });

  expect(api.get).toHaveBeenCalledWith("/svc/accounts", {
    signal: expect.any(AbortSignal),
  });
  expect(state.accounts.map((item) => item.id)).toEqual([8]);
});


test("failed bound update does not optimistically mutate state", async () => {
  const state = createState([{ id: 7, email: "u@example.com", bound: false }]);
  const api = { patch: vi.fn().mockRejectedValue(new Error("failed")) };

  await expect(updateBound({ api, state, id: 7, bound: true })).rejects.toThrow("failed");

  expect(state.accounts[0].bound).toBe(false);
});


test("failed import keeps the previous account metadata", async () => {
  const state = createState([{ id: 7, email: "u@example.com" }]);
  const api = { post: vi.fn().mockRejectedValue(new Error("failed")) };

  await expect(importAccounts({
    api,
    state,
    accounts: [{
      email: "next@example.com",
      password: "secret",
      clientId: "client",
      refreshToken: "refresh",
    }],
  })).rejects.toThrow("failed");

  expect(state.accounts.map((item) => item.id)).toEqual([7]);
});


test("batch limits reject work before an API request", async () => {
  const state = createState();
  const api = { post: vi.fn() };

  await expect(deleteAccounts({
    api,
    state,
    ids: Array.from({ length: 1001 }, (_, index) => index + 1),
  })).rejects.toThrow(/1–1000/);
  await expect(checkBound({
    api,
    state,
    ids: Array.from({ length: 21 }, (_, index) => index + 1),
  })).rejects.toThrow(/1–20/);

  expect(api.post).not.toHaveBeenCalled();
});


test("paste imports reject more than two MiB by encoded byte length", () => {
  expect(() => parseImportText("a".repeat((2 * 1024 * 1024) + 1))).toThrow(/2 MiB/);
});


test("only the newest account load may replace metadata", async () => {
  const state = createState([{ id: 1, email: "initial@example.com" }]);
  const pending = [];
  const api = {
    get: vi.fn((_path, { signal }) => new Promise((resolve) => {
      pending.push({ resolve, signal });
    })),
  };

  const first = loadAccounts({ api, state });
  const second = loadAccounts({ api, state });
  expect(pending[0].signal.aborted).toBe(true);

  pending[1].resolve([{ id: 2, email: "newest@example.com" }]);
  await second;
  pending[0].resolve([{ id: 3, email: "stale@example.com" }]);
  await first;

  expect(state.accounts.map((account) => account.email)).toEqual(["newest@example.com"]);
});


test("pasted table data is split automatically regardless of column order", () => {
  const uuid = "123e4567-e89b-12d3-a456-426614174000";
  const token = "M.C123_BAY.0.U." + "x".repeat(80);
  // Excel paste: tab separated, header row, extra columns, token before client id
  const parsed = parseImportText([
    "序号\t邮箱\t密码\tRefresh Token\tClient ID\t备注",
    `1\ta@outlook.com\tpw-a123456\t${token}\t${uuid}\t已售`,
    `2\tb@outlook.com\tpw-b123456\t${token}\t${uuid}\t`,
  ].join("\n"));
  expect(parsed).toHaveLength(2);
  expect(parsed[0]).toEqual({
    email: "a@outlook.com", password: "pw-a123456",
    clientId: uuid, refreshToken: token,
  });

  // No header, pipe separated, seller order email|password|token|clientId
  const piped = parseImportText(`c@outlook.com|pw-c123456|${token}|${uuid}`);
  expect(piped[0].clientId).toBe(uuid);
  expect(piped[0].refreshToken).toBe(token);
  expect(piped[0].password).toBe("pw-c123456");

  // Comma separated without header
  const csv = parseImportText(`d@outlook.com,pw-d123456,${uuid},${token}`);
  expect(csv[0].email).toBe("d@outlook.com");
  expect(csv[0].clientId).toBe(uuid);
});


test("Gmail table rows are split automatically including client secret", () => {
  const parsed = parseImportText([
    "邮箱\t密码\tClient ID\tClient Secret\tRefresh Token",
    "a@gmail.com\tpw-a123456\t123.apps.googleusercontent.com\tGOCSPX-abc123\t1//refresh-token-value",
  ].join("\n"));
  expect(parsed[0]).toEqual({
    email: "a@gmail.com",
    password: "pw-a123456",
    clientId: "123.apps.googleusercontent.com",
    refreshToken: "1//refresh-token-value",
    clientSecret: "GOCSPX-abc123",
  });

  // No header, any order: shapes identify each column.
  const piped = parseImportText(
    "b@gmail.com|pw-b123456|1//refresh-token-value|GOCSPX-def456|456.apps.googleusercontent.com",
  );
  expect(piped[0].clientId).toBe("456.apps.googleusercontent.com");
  expect(piped[0].clientSecret).toBe("GOCSPX-def456");
  expect(piped[0].refreshToken).toBe("1//refresh-token-value");
});


test("Google password accounts with recovery email are parsed", () => {
  const parsed = parseImportText([
    "user@gan.example.com----pw12345678----recovery@qq.com",
    "------------",
    "user2@yan.example.com----pw87654321----recovery2@126.com",
  ].join("\n"));
  expect(parsed).toHaveLength(2);
  expect(parsed[0]).toEqual({
    email: "user@gan.example.com",
    password: "pw12345678",
    clientId: "",
    refreshToken: "",
    recoveryEmail: "recovery@qq.com",
  });
});


test("NetEase authorization-code accounts are parsed", () => {
  const parsed = parseImportText([
    "user@163.com----authcode123456",
    "user2@126.com----authcode654321----recovery@qq.com",
    "user3@yeah.net----authcode111111----备注",
    "user4@188.com----authcode222222",
  ].join("\n"));
  expect(parsed).toHaveLength(4);
  expect(parsed[0]).toEqual({
    email: "user@163.com",
    password: "authcode123456",
    clientId: "",
    refreshToken: "",
  });
  expect(parsed[1].recoveryEmail).toBe("recovery@qq.com");
  expect(parsed[2].password).toBe("authcode111111");
  expect(parsed[3].email).toBe("user4@188.com");

  const headed = parseImportText([
    "网易邮箱\t客户端授权码",
    "headed@vip.163.com\tauthcode333333",
  ].join("\n"));
  expect(headed[0]).toEqual({
    email: "headed@vip.163.com",
    password: "authcode333333",
    clientId: "",
    refreshToken: "",
  });
});

test("checkForUpdate queries the local update endpoint", async () => {
  const api = {
    get: vi.fn(async () => ({
      updateAvailable: true,
      latestVersion: "2026-12-22a",
      currentVersion: "2026-12-21b",
      downloadUrl: "https://example.test/windows.zip",
    })),
  };
  const result = await checkForUpdate({ api });
  expect(api.get).toHaveBeenCalledWith("/svc/check-update");
  expect(result.updateAvailable).toBe(true);
  expect(result.latestVersion).toBe("2026-12-22a");
});

test("isAndroidApp detects the Android clipboard bridge", () => {
  expect(isAndroidApp()).toBe(false);
  globalThis.AndroidClipboard = { copy: () => true };
  try {
    expect(isAndroidApp()).toBe(true);
  } finally {
    delete globalThis.AndroidClipboard;
  }
});

test("filterAccounts supports bound and invalid navigation filters", () => {
  const accounts = [
    { email: "a@outlook.com", bound: true, flag: "red", tokenValid: true },
    { email: "b@outlook.com", bound: false, flag: "", tokenValid: false },
    { email: "c@126.com", bound: true, flag: "green", tokenValid: false },
    { email: "d@126.com", bound: true, tokenValid: true },
  ];
  expect(filterAccounts(accounts).map((a) => a.email)).toHaveLength(4);
  // 已绑定 = red + green (legacy bound without flag counts as red).
  expect(filterAccounts(accounts, { boundOnly: true }).map((a) => a.email))
    .toEqual(["a@outlook.com", "c@126.com", "d@126.com"]);
  expect(filterAccounts(accounts, { flagFilter: "red" }).map((a) => a.email))
    .toEqual(["a@outlook.com", "d@126.com"]);
  expect(filterAccounts(accounts, { flagFilter: "green" }).map((a) => a.email))
    .toEqual(["c@126.com"]);
  expect(filterAccounts(accounts, { invalidOnly: true }).map((a) => a.email))
    .toEqual(["b@outlook.com", "c@126.com"]);
  expect(filterAccounts(accounts, { flagFilter: "green", query: "126" })
    .map((a) => a.email)).toEqual(["c@126.com"]);
});

test("filterAccounts puts pinned first, newest pin on top, within filters", () => {
  const accounts = [
    { email: "a@qq.com", bound: false, flag: "", tokenValid: true },
    { email: "b@qq.com", bound: false, flag: "", tokenValid: true,
      pinned: true, pinnedAt: "2026-07-13T08:00:00Z" },
    { email: "c@163.com", bound: false, flag: "", tokenValid: true,
      pinned: true, pinnedAt: "2026-07-13T09:00:00Z" },
    { email: "d@qq.com", bound: false, flag: "", tokenValid: true },
  ];
  expect(filterAccounts(accounts).map((a) => a.email)).toEqual([
    "c@163.com", "b@qq.com", "a@qq.com", "d@qq.com",
  ]);
  // Within the QQ provider filter the pinned QQ mailbox leads.
  expect(filterAccounts(accounts, { providerFilter: "qq" })
    .map((a) => a.email)).toEqual(["b@qq.com", "a@qq.com", "d@qq.com"]);
  expect(filterAccounts(accounts, { query: "qq" }).map((a) => a.email))
    .toEqual(["b@qq.com", "a@qq.com", "d@qq.com"]);
});
