// @vitest-environment jsdom

import { afterEach, expect, test, vi } from "vitest";

import { createState } from "../../mail_manager/static/js/state.js";


afterEach(() => {
  vi.useRealTimers();
});


test("account state retains metadata but discards credential fields", () => {
  const state = createState([{ 
    id: 7,
    email: "user@example.com",
    bound: false,
    tokenValid: true,
    password: "mail-secret",
    refreshToken: "refresh-secret",
  }]);

  expect(state.accounts).toEqual([{
    id: 7,
    email: "user@example.com",
    lastRefreshTime: null,
    bound: false,
    flag: "",
    boundAt: null,
    tokenValid: true,
    verificationCode: null,
    verificationCodeReceivedAt: null,
    verificationCodeSender: null,
    pinned: false,
    pinnedAt: null,
  }]);
  expect(JSON.stringify(state.accounts)).not.toContain("secret");
});


test("account state updates refreshed verification code in place", () => {
  const state = createState([{ id: 7, email: "user@example.com" }]);

  const updated = state.updateAccount(7, {
    verificationCode: "482913",
    verificationCodeReceivedAt: "2026-12-17T01:38:00Z",
    lastRefreshTime: "2026-12-17T01:39:36Z",
    tokenValid: true,
  });

  expect(updated.verificationCode).toBe("482913");
  expect(updated.verificationCodeReceivedAt).toBe("2026-12-17T01:38:00Z");
  expect(state.accounts[0].lastRefreshTime).toBe("2026-12-17T01:39:36Z");
  expect(state.updateAccount(999, { verificationCode: "000000" })).toBeNull();
});


test("frontend state never accesses Web Storage", () => {
  const localSpy = vi.spyOn(Storage.prototype, "setItem");
  const sessionSpy = vi.spyOn(Storage.prototype, "setItem");
  const state = createState([{ id: 7, email: "user@example.com" }]);

  state.setAccounts([{ id: 8, email: "next@example.com" }]);
  state.updateAccount(8, { verificationCode: "482913" });

  expect(localSpy).not.toHaveBeenCalled();
  expect(sessionSpy).not.toHaveBeenCalled();
});
