import { createMailFrame } from "./mail-frame.js";


function element(tagName, className, text) {
  const node = document.createElement(tagName);
  if (className) {
    node.className = className;
  }
  if (text !== undefined) {
    node.textContent = String(text);
  }
  return node;
}


function actionButton(action, label, accountId) {
  const button = element("button", "table-action", label);
  button.type = "button";
  button.dataset.action = action;
  if (accountId !== undefined) {
    button.dataset.accountId = String(accountId);
  }
  return button;
}


function statusBadge(enabled, positiveText, negativeText) {
  return element(
    "span",
    enabled ? "status-badge is-positive" : "status-badge is-muted",
    enabled ? positiveText : negativeText,
  );
}


// Received time only (HH:mm:ss), never the date: the code column
// sizes to its content and the date made it needlessly wide.
export function formatTimeOnly(value) {
  if (!value) {
    return null;
  }
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) {
    const match = String(value).match(/\b(\d{2}):(\d{2}):(\d{2})\b/);
    return match ? `${match[1]}:${match[2]}:${match[3]}` : null;
  }
  const pad = (part) => String(part).padStart(2, "0");
  return `${pad(date.getHours())}:${pad(date.getMinutes())}`
    + `:${pad(date.getSeconds())}`;
}


export function renderAccountRow(
  parent,
  account,
  { selected = false, refreshing = false } = {},
) {
  const row = document.createElement("tr");
  row.dataset.accountId = String(account.id);

  const selectionCell = document.createElement("td");
  const selection = document.createElement("input");
  selection.type = "checkbox";
  selection.className = "account-select";
  selection.checked = selected;
  selection.dataset.accountId = String(account.id);
  selection.setAttribute("aria-label", `选择 ${String(account.email || "")}`);
  selectionCell.append(selection);

  const emailCell = document.createElement("td");
  emailCell.className = "account-email";
  const flag = account.flag === "red" || account.flag === "green"
    ? account.flag
    : (account.bound ? "red" : "");
  const emailButton = actionButton("mail", account.email || "", account.id);
  emailButton.className = flag === "green"
    ? "account-email-link is-bound is-flag-green"
    : flag === "red"
      ? "account-email-link is-bound is-flag-red"
      : "account-email-link";
  emailButton.title = flag === "green"
    ? "已完成，点击查询最新邮件"
    : flag === "red"
      ? "未完成，点击查询最新邮件"
      : "点击查询最新邮件";
  const copyEmailButton = actionButton("copy-email", "复制", account.id);
  copyEmailButton.className = "copy-email-button";
  copyEmailButton.title = `复制邮箱 ${String(account.email || "")}`;
  copyEmailButton.setAttribute(
    "aria-label",
    `复制邮箱 ${String(account.email || "")}`,
  );
  const pinned = Boolean(account.pinned || account.pinnedAt);
  const pinButton = actionButton("toggle-pin", "", account.id);
  pinButton.className = `pin-button${pinned ? " is-pinned" : ""}`;
  const pinSvg = document.createElementNS(
    "http://www.w3.org/2000/svg", "svg",
  );
  pinSvg.setAttribute("viewBox", "0 0 24 24");
  pinSvg.setAttribute("width", "15");
  pinSvg.setAttribute("height", "15");
  pinSvg.setAttribute("aria-hidden", "true");
  const pinPath = document.createElementNS(
    "http://www.w3.org/2000/svg", "path",
  );
  pinPath.setAttribute(
    "d",
    "M14 3l7 7-3 1-4 6v3l-2 2-1-5-5 5-1.4-1.4 5-5-5-1 2-2h3l6-4 1-3z",
  );
  pinPath.setAttribute("fill", pinned ? "currentColor" : "none");
  pinPath.setAttribute("stroke", "currentColor");
  pinPath.setAttribute("stroke-width", "1.6");
  pinPath.setAttribute("stroke-linejoin", "round");
  pinSvg.append(pinPath);
  pinButton.append(pinSvg);
  pinButton.title = pinned ? "取消置顶" : "置顶邮箱";
  pinButton.setAttribute("aria-label", pinButton.title);
  pinButton.setAttribute("aria-pressed", String(pinned));
  const emailWrap = element("span", "account-email-wrap");
  emailWrap.append(pinButton, emailButton, copyEmailButton);
  emailCell.append(emailWrap);

  const boundCell = document.createElement("td");
  boundCell.append(statusBadge(
    Boolean(flag),
    flag === "green" ? "已完成" : "未完成",
    "未绑定",
  ));

  const tokenCell = document.createElement("td");
  tokenCell.append(statusBadge(account.tokenValid !== false, "可用", "已失效"));

  const codeCell = element("td", "account-code");
  if (account.verificationCode) {
    const codeButton = actionButton(
      "copy-code",
      account.verificationCode,
      account.id,
    );
    codeButton.className = "verification-code";
    codeButton.title = "点击复制验证码";
    codeButton.setAttribute(
      "aria-label",
      `复制 ${String(account.email || "")} 的验证码 ${account.verificationCode}`,
    );
    codeCell.append(codeButton);
    const receivedAt = formatTimeOnly(account.verificationCodeReceivedAt);
    const project = account.verificationCodeSender || "收到";
    const time = element(
      "div",
      "verification-code-time",
      receivedAt ? `${project}：${receivedAt}` : `${project}：--:--:--`,
    );
    time.title = "验证码收到时间，不可复制";
    codeCell.append(time);
  } else {
    const empty = element("span", "verification-code-empty", "—");
    empty.title = "刷新邮件后显示验证码";
    codeCell.append(empty);
  }

  const actionsCell = element("td", "account-actions");
  const refreshButton = actionButton(
    "refresh-mail",
    refreshing ? "刷新中…" : "刷新邮件",
    account.id,
  );
  refreshButton.disabled = refreshing;
  // Red flag over green flag, stacked right after 刷新邮件 (Android).
  const flagButtons = element("span", "flag-buttons");
  for (const [color, label] of [["red", "未完成"], ["green", "已完成"]]) {
    const marked = flag === color;
    const flagButton = actionButton(
      `flag-${color}`,
      marked ? "⚑" : "⚐",
      account.id,
    );
    flagButton.className = `flag-button flag-${color}${marked ? " is-marked" : ""}`;
    flagButton.title = marked ? `取消${label}标记` : `标记${label}`;
    flagButton.setAttribute("aria-label", flagButton.title);
    flagButton.setAttribute("aria-pressed", String(marked));
    flagButtons.append(flagButton);
  }
  actionsCell.append(
    refreshButton,
    flagButtons,
    actionButton("google-auth", "授权", account.id),
    actionButton("toggle-bound", account.bound ? "取消绑定" : "标记绑定", account.id),
    actionButton("delete", "删除", account.id),
  );

  row.append(
    selectionCell,
    emailCell,
    boundCell,
    tokenCell,
    codeCell,
    actionsCell,
  );
  parent.append(row);
  return row;
}


export function renderAccountRows(
  parent,
  accounts,
  selectedIds = new Set(),
  refreshingIds = new Set(),
  emptyMessage = "没有匹配的账号",
) {
  parent.replaceChildren();
  for (const account of accounts) {
    renderAccountRow(parent, account, {
      selected: selectedIds.has(account.id),
      refreshing: refreshingIds.has(account.id),
    });
  }
  if (accounts.length === 0) {
    const row = document.createElement("tr");
    const cell = element("td", "empty-cell", emptyMessage);
    cell.colSpan = 6;
    row.append(cell);
    parent.append(row);
  }
}


export function renderMailList(parent, messages) {
  parent.replaceChildren();
  messages.forEach((message, index) => {
    const button = element("button", "mail-list-item");
    button.type = "button";
    button.dataset.mailIndex = String(index);
    button.append(
      element("strong", "mail-subject", message.subject || "（无主题）"),
      element("span", "mail-sender", message.sender || message.from || "未知发件人"),
      element(
        "time",
        "mail-time",
        message.receivedAt || message.receivedDateTime || message.date || "",
      ),
    );
    parent.append(button);
  });
  if (messages.length === 0) {
    parent.append(element("p", "empty-state", "该文件夹暂无邮件"));
  }
}


export function renderMailNotice(parent, text, tone = "") {
  parent.replaceChildren();
  const notice = element(
    "p",
    tone === "error" ? "empty-state mail-load-error" : "empty-state",
    text,
  );
  parent.append(notice);
}


export function renderMailDetail(parent, message) {
  parent.replaceChildren();
  if (!message) {
    parent.append(element("p", "empty-state", "选择一封邮件查看正文"));
    return;
  }

  const header = element("header", "mail-detail-header");
  header.append(
    element("h3", "mail-detail-subject", message.subject || "（无主题）"),
    element("p", "mail-detail-sender", message.sender || message.from || "未知发件人"),
  );
  parent.append(header);

  const body = message.body || {};
  const contentType = String(body.contentType || body.content_type || "text").toLowerCase();
  const content = body.content ?? message.bodyPreview ?? "";
  if (contentType === "html") {
    parent.append(createMailFrame(content));
    return;
  }
  parent.append(element("pre", "mail-plain-text", content));
}


let statusTimer = null;
export function setStatus(target, message, tone = "neutral") {
  target.textContent = String(message || "");
  target.dataset.tone = tone;
  clearTimeout(statusTimer);
  if (message) {
    statusTimer = setTimeout(() => {
      target.textContent = "";
    }, 2600);
  }
}
