// @vitest-environment jsdom

import { beforeEach, expect, test } from "vitest";

import {
  formatTimeOnly,
  renderAccountRow,
  renderMailDetail,
  renderMailList,
} from "../../mail_manager/static/js/render.js";


beforeEach(() => {
  document.body.replaceChildren();
});


test("account metadata is rendered as text", () => {
  const table = document.createElement("table");
  const rows = document.createElement("tbody");
  table.append(rows);
  document.body.append(table);

  renderAccountRow(rows, {
    id: 1,
    email: "<img src=x onerror=alert(1)>",
    bound: false,
    tokenValid: true,
  });

  expect(document.querySelector("img")).toBeNull();
  expect(document.body.textContent).toContain("<img src=x onerror=alert(1)>");
});


test("account row shows copyable code and refresh action without refresh-time column", () => {
  const table = document.createElement("table");
  const rows = document.createElement("tbody");
  table.append(rows);
  document.body.append(table);

  renderAccountRow(rows, {
    id: 9,
    email: "person@example.com",
    bound: true,
    tokenValid: true,
    lastRefreshTime: "2026-12-17T01:39:36Z",
    verificationCode: "482913",
    verificationCodeReceivedAt: "2026-12-17T01:38:00Z",
    verificationCodeSender: "OpenAI",
  });

  const cells = [...rows.querySelectorAll("td")];
  expect(cells).toHaveLength(6);
  expect(rows.querySelector(".account-email-link")?.classList.contains("is-bound"))
    .toBe(true);
  const copyEmail = cells[1].querySelector('[data-action="copy-email"]');
  expect(copyEmail?.textContent).toBe("复制");
  expect(copyEmail?.getAttribute("aria-label")).toBe("复制邮箱 person@example.com");
  expect(cells[1].querySelector(".account-email-wrap")?.lastElementChild)
    .toBe(copyEmail);
  expect(cells[4].querySelector('[data-action="copy-code"]')?.textContent)
    .toBe("482913");
  const codeTime = cells[4].querySelector(".verification-code-time");
  expect(codeTime?.tagName).toBe("DIV");
  // Time only, no date (2026-12-23); not inside the copy button.
  expect(codeTime?.textContent).toMatch(/^OpenAI：\d{2}:38:00$/);
  expect(codeTime?.textContent).not.toContain("2026");
  expect(codeTime?.closest("button")).toBeNull();
  expect(cells[5].querySelector('[data-action="refresh-mail"]')?.textContent)
    .toBe("刷新邮件");
  expect(cells[5].querySelector('[data-action="mail"]')).toBeNull();
  expect([...cells[5].querySelectorAll("button")].map((button) => button.textContent))
    .toEqual(["刷新邮件", "⚑", "⚐", "授权", "取消绑定", "删除"]);
  // Flags stacked red over green right after 刷新邮件; bound = red marked.
  const flagButtons = [...cells[5].querySelectorAll(".flag-button")];
  expect(flagButtons.map((b) => b.dataset.action))
    .toEqual(["flag-red", "flag-green"]);
  expect(flagButtons[0].classList.contains("is-marked")).toBe(true);
  expect(flagButtons[1].classList.contains("is-marked")).toBe(false);
  expect(rows.querySelector(".account-email-link")
    .classList.contains("is-flag-red")).toBe(true);
  expect(rows.querySelector('[data-action="reveal"]')).toBeNull();
  expect(rows.textContent).not.toContain("查看");
});


test("mail metadata never becomes executable markup", () => {
  const list = document.createElement("div");
  document.body.append(list);

  renderMailList(list, [{
    id: "message-1",
    subject: "<svg onload=alert(1)>",
    sender: "<img src=x onerror=alert(2)>",
    receivedAt: "2026-07-13T10:00:00Z",
  }]);

  expect(list.querySelector("svg")).toBeNull();
  expect(list.querySelector("img")).toBeNull();
  expect(list.textContent).toContain("<svg onload=alert(1)>");
  expect(list.textContent).toContain("<img src=x onerror=alert(2)>");
});


test("plain-text mail body is assigned through textContent", () => {
  const detail = document.createElement("section");
  document.body.append(detail);

  renderMailDetail(detail, {
    subject: "Plain message",
    sender: "sender@example.com",
    body: { contentType: "text", content: "<script>alert(1)</script>" },
  });

  expect(detail.querySelector("script")).toBeNull();
  expect(detail.querySelector("iframe")).toBeNull();
  expect(detail.textContent).toContain("<script>alert(1)</script>");
});



test("formatTimeOnly shows HH:mm:ss and never a date", () => {
  expect(formatTimeOnly("2026-12-17T01:38:05Z")).toMatch(/^\d{2}:38:05$/);
  expect(formatTimeOnly("2026-12-17 01:38:05")).toBe("01:38:05");
  expect(formatTimeOnly("not a date")).toBeNull();
  expect(formatTimeOnly(null)).toBeNull();
  expect(formatTimeOnly("")).toBeNull();
});


test("green flag marks email green and green flag button solid", () => {
  const table = document.createElement("table");
  const rows = document.createElement("tbody");
  table.append(rows);
  document.body.append(table);
  renderAccountRow(rows, {
    id: 3, email: "g@example.com", bound: true, flag: "green",
    tokenValid: true,
  });
  const link = rows.querySelector(".account-email-link");
  expect(link.classList.contains("is-flag-green")).toBe(true);
  expect(link.title).toContain("已完成");
  expect(rows.querySelector('[data-action="flag-green"]')
    .classList.contains("is-marked")).toBe(true);
  expect(rows.querySelector('[data-action="flag-red"]')
    .classList.contains("is-marked")).toBe(false);
  expect(rows.textContent).toContain("已完成");
});
