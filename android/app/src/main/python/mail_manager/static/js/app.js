import { ApiClient } from "./api.js";
import { paginate } from "./pagination.js";
import {
  renderAccountRows,
  renderMailDetail,
  renderMailList,
  renderMailNotice,
  setStatus,
} from "./render.js";
import { createState } from "./state.js";


const IMPORT_FIELDS = ["email", "password", "clientId", "refreshToken"];
const IMPORT_LIMIT = 1000;
const MAX_IMPORT_BYTES = 2 * 1024 * 1024;
const STALE_RESULT = Symbol("stale-result");
const accountLoads = new WeakMap();
const PROVIDER_FILTERS = {
  outlook: {
    label: "Outlook",
    domains: new Set(["outlook.com", "hotmail.com", "live.com", "msn.com"]),
  },
  "163": { label: "163", domains: new Set(["163.com", "163.net"]) },
  "126": { label: "126", domains: new Set(["126.com"]) },
  yeah: { label: "yeah.net", domains: new Set(["yeah.net"]) },
  "188": { label: "188", domains: new Set(["188.com"]) },
  vip: {
    label: "vip邮箱",
    domains: new Set(["vip.163.com", "vip.126.com", "vip.188.com"]),
  },
  qq: { label: "QQ", domains: new Set(["qq.com", "foxmail.com"]) },
};

function matchesProviderFilter(account, providerFilter) {
  if (!providerFilter) {
    return true;
  }
  const domain = String(account.email || "").split("@").at(-1).toLocaleLowerCase();
  return PROVIDER_FILTERS[providerFilter]?.domains.has(domain) ?? false;
}


function validateImportRecord(record, lineNumber) {
  if (!record || typeof record !== "object" || Array.isArray(record)) {
    throw new Error(`第 ${lineNumber} 行不是账号对象`);
  }
  const normalized = {};
  for (const field of IMPORT_FIELDS) {
    // clientId/refreshToken may be omitted for password-only (IMAP)
    // accounts such as email----password----recoveryEmail.
    const value = record[field] ?? "";
    if (typeof value !== "string") {
      throw new Error(`第 ${lineNumber} 行缺少 ${field}`);
    }
    normalized[field] = value;
  }
  if (!normalized.email.trim()) {
    throw new Error(`第 ${lineNumber} 行包含空的必填字段`);
  }
  const hasOauth = normalized.clientId.trim() && normalized.refreshToken.trim();
  if (!hasOauth && !normalized.password) {
    throw new Error(`第 ${lineNumber} 行包含空的必填字段`);
  }
  if (typeof record.clientSecret === "string" && record.clientSecret.trim()) {
    normalized.clientSecret = record.clientSecret;
  }
  if (typeof record.recoveryEmail === "string" && record.recoveryEmail.trim()) {
    normalized.recoveryEmail = record.recoveryEmail;
  }
  if (record.flag === "red" || record.flag === "green" || record.flag === "") {
    normalized.flag = record.flag;
  } else if (typeof record.bound === "boolean") {
    normalized.flag = record.bound ? "red" : "";
  }
  if (typeof record.pinned === "boolean") {
    normalized.pinned = record.pinned;
  }
  if (typeof record.pinnedAt === "string" && record.pinnedAt.trim()) {
    normalized.pinnedAt = record.pinnedAt;
    if (normalized.pinned === undefined) normalized.pinned = true;
  }
  return normalized;
}


const EMAIL_RE = /^[^\s@|]+@[^\s@|]+\.[^\s@|]+$/;
const UUID_RE = /^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$/;
const HEADER_ALIASES = {
  email: ["email", "mail", "邮箱", "邮箱账号", "邮箱地址", "账号", "帐号", "用户名", "outlook", "微软账号", "microsoft账号", "网易邮箱", "网易账号"],
  password: ["password", "pass", "pwd", "密码", "邮箱密码", "授权码", "客户端授权码", "网易授权码", "应用专用密码"],
  clientId: ["clientid", "client", "客户端id", "客户端", "应用id", "appid", "client_id"],
  refreshToken: ["refreshtoken", "refresh", "token", "刷新令牌", "令牌", "refresh_token", "refreshtoken值"],
  clientSecret: ["clientsecret", "secret", "客户端密钥", "密钥", "client_secret"],
  recoveryEmail: ["recoveryemail", "recovery", "恢复邮箱", "辅助邮箱", "备用邮箱"],
};

function splitTableLine(line) {
  let fields;
  if (line.includes("\t")) {
    fields = line.split("\t");
  } else if (line.includes("----")) {
    fields = line.split("----");
  } else if (line.includes("|")) {
    fields = line.split("|");
  } else if (line.includes(";")) {
    fields = line.split(";");
  } else if (line.includes(",")) {
    // Minimal CSV: commas outside double quotes.
    fields = [];
    let current = "";
    let quoted = false;
    for (const ch of line) {
      if (ch === '"') {
        quoted = !quoted;
      } else if (ch === "," && !quoted) {
        fields.push(current);
        current = "";
      } else {
        current += ch;
      }
    }
    fields.push(current);
  } else {
    fields = line.split(/\s+/);
  }
  return fields.map((field) => field.trim().replace(/^"|"$/g, "").trim());
}

function headerMapping(fields) {
  const mapping = {};
  fields.forEach((field, index) => {
    const key = field.toLowerCase().replace(/[\s_-]+/g, "");
    for (const [name, aliases] of Object.entries(HEADER_ALIASES)) {
      const normalized = aliases.map((alias) => alias.toLowerCase().replace(/[\s_-]+/g, ""));
      if (normalized.includes(key) && mapping[name] === undefined) {
        mapping[name] = index;
      }
    }
  });
  // A header row names the email column plus at least one other field.
  return mapping.email !== undefined && Object.keys(mapping).length >= 2
    ? mapping
    : null;
}

function recordFromFields(fields, lineNumber) {
  const clean = fields.filter((field) => field !== "");
  const emailIndex = clean.findIndex((field) => EMAIL_RE.test(field));
  const recoveryIndex = clean.findIndex(
    (field, index) => index !== emailIndex && EMAIL_RE.test(field),
  );
  if (emailIndex >= 0 && recoveryIndex >= 0) {
    const passwordIndex = clean.findIndex(
      (field, index) => index !== emailIndex && index !== recoveryIndex
        && !/^\d+$/.test(field),
    );
    if (passwordIndex >= 0) {
      return validateImportRecord({
        email: clean[emailIndex],
        password: clean[passwordIndex],
        clientId: "",
        refreshToken: "",
        recoveryEmail: clean[recoveryIndex],
      }, lineNumber);
    }
  }
  const emailDomain = emailIndex >= 0
    ? clean[emailIndex].split("@").at(-1).toLowerCase()
    : "";
  const neteaseDomains = new Set([
    "163.com", "126.com", "yeah.net", "188.com",
    "vip.163.com", "vip.126.com", "163.net",
  ]);
  if (emailIndex >= 0 && neteaseDomains.has(emailDomain)) {
    // 网易邮箱：邮箱----客户端授权码（可再带辅助邮箱/备注列）
    const passwordIndex = clean.findIndex(
      (field, index) => index !== emailIndex && index !== recoveryIndex,
    );
    if (passwordIndex >= 0) {
      return validateImportRecord({
        email: clean[emailIndex],
        password: clean[passwordIndex],
        clientId: "",
        refreshToken: "",
        recoveryEmail: recoveryIndex >= 0 ? clean[recoveryIndex] : undefined,
      }, lineNumber);
    }
  }
  if (clean.length === 2 && emailIndex >= 0) {
    // 两列密码/授权码账号：邮箱----密码（网易/QQ/Gmail 应用专用密码等）
    const passwordIndex = emailIndex === 0 ? 1 : 0;
    return validateImportRecord({
      email: clean[emailIndex],
      password: clean[passwordIndex],
      clientId: "",
      refreshToken: "",
    }, lineNumber);
  }
  const googleClientIndex = clean.findIndex(
    (field) => field.toLowerCase().endsWith(".apps.googleusercontent.com"),
  );
  const secretIndex = clean.findIndex((field) => field.startsWith("GOCSPX-"));
  const gmailTokenIndex = clean.findIndex((field) => field.startsWith("1//"));
  if (emailIndex >= 0 && googleClientIndex >= 0 && gmailTokenIndex >= 0) {
    const used = new Set([emailIndex, googleClientIndex, gmailTokenIndex, secretIndex]);
    const passwordIndex = clean.findIndex(
      (field, index) => !used.has(index) && !/^\d+$/.test(field),
    );
    return validateImportRecord({
      email: clean[emailIndex],
      password: passwordIndex >= 0 ? clean[passwordIndex] : "",
      clientId: clean[googleClientIndex],
      refreshToken: clean[gmailTokenIndex],
      clientSecret: secretIndex >= 0 ? clean[secretIndex] : undefined,
    }, lineNumber);
  }
  const uuidIndex = clean.findIndex((field) => UUID_RE.test(field));
  let tokenIndex = -1;
  let tokenLength = 39;
  clean.forEach((field, index) => {
    if (index !== emailIndex && index !== uuidIndex && field.length > tokenLength) {
      tokenIndex = index;
      tokenLength = field.length;
    }
  });

  if (emailIndex >= 0 && uuidIndex >= 0 && tokenIndex >= 0) {
    // Password is the first remaining field that is not a row number.
    const passwordIndex = clean.findIndex((field, index) => (
      index !== emailIndex && index !== uuidIndex && index !== tokenIndex
      && !/^\d+$/.test(field)
    ));
    if (passwordIndex >= 0) {
      return validateImportRecord({
        email: clean[emailIndex],
        password: clean[passwordIndex],
        clientId: clean[uuidIndex],
        refreshToken: clean[tokenIndex],
      }, lineNumber);
    }
  }

  // Legacy positional order: email, password, clientId, refreshToken.
  if (clean.length === 4 && emailIndex === 0) {
    return validateImportRecord({
      email: clean[0],
      password: clean[1],
      clientId: clean[2],
      refreshToken: clean[3],
    }, lineNumber);
  }
  throw new Error(
    `第 ${lineNumber} 行无法识别：Outlook 需要邮箱、密码、Client ID 和 Refresh Token 四列；网易邮箱用 邮箱----客户端授权码 两列`,
  );
}

export function parseImportText(source) {
  const text = String(source || "");
  if (new TextEncoder().encode(text).byteLength > MAX_IMPORT_BYTES) {
    throw new Error("导入内容不能超过 2 MiB");
  }
  const lines = text
    .replace(/^\uFEFF/, "")
    .split(/\r?\n/)
    .map((line) => line.trim())
    .filter((line) => line && !/^-+$/.test(line));
  if (lines.length === 0) {
    throw new Error("没有可导入的账号");
  }

  const accounts = [];
  let mapping = null;
  lines.forEach((line, index) => {
    const lineNumber = index + 1;
    if (line.startsWith("{")) {
      let record;
      try {
        record = JSON.parse(line);
      } catch {
        throw new Error(`第 ${lineNumber} 行不是有效 JSON`);
      }
      accounts.push(validateImportRecord(record, lineNumber));
      return;
    }
    const fields = splitTableLine(line);
    if (index === 0) {
      mapping = headerMapping(fields);
      if (mapping) {
        const required = mapping.clientId !== undefined
          || mapping.refreshToken !== undefined
          ? IMPORT_FIELDS
          : ["email", "password"];
        const missing = required.filter((field) => mapping[field] === undefined);
        if (missing.length > 0) {
          throw new Error(`表头缺少列：${missing.join("、")}`);
        }
        return; // header row
      }
    }
    if (mapping) {
      const record = {};
      for (const field of IMPORT_FIELDS) {
        record[field] = mapping[field] === undefined
          ? ""
          : fields[mapping[field]] ?? "";
      }
      if (mapping.clientSecret !== undefined) {
        record.clientSecret = fields[mapping.clientSecret] ?? "";
      }
      if (mapping.recoveryEmail !== undefined) {
        record.recoveryEmail = fields[mapping.recoveryEmail] ?? "";
      }
      accounts.push(validateImportRecord(record, lineNumber));
      return;
    }
    accounts.push(recordFromFields(fields, lineNumber));
  });

  if (accounts.length === 0) {
    throw new Error("没有可导入的账号");
  }
  if (accounts.length > IMPORT_LIMIT) {
    throw new Error(`单次最多导入 ${IMPORT_LIMIT} 个账号`);
  }
  return accounts;
}


export async function loadAccounts({ api, state }) {
  const previous = accountLoads.get(state);
  previous?.controller.abort();
  const controller = new AbortController();
  const version = (previous?.version || 0) + 1;
  accountLoads.set(state, { controller, version });
  try {
    const accounts = await api.get("/svc/accounts", { signal: controller.signal });
    const current = accountLoads.get(state);
    if (current?.version === version && !controller.signal.aborted) {
      state.setAccounts(accounts);
    }
    return state.accounts;
  } catch (error) {
    if (controller.signal.aborted) {
      return state.accounts;
    }
    throw error;
  } finally {
    if (accountLoads.get(state)?.version === version) {
      accountLoads.delete(state);
    }
  }
}


export function accountFlag(account) {
  if (account.flag === "red" || account.flag === "green") return account.flag;
  return account.bound ? "red" : "";
}

export function filterAccounts(accounts, {
  boundOnly = false,
  invalidOnly = false,
  providerFilter = "",
  flagFilter = "",
  query = "",
} = {}) {
  const needle = query.trim().toLocaleLowerCase();
  // Pinned mailboxes first (most recently pinned on top) within the
  // current filter/search result; the rest keep their original order.
  const ordered = accounts
    .map((account, index) => ({ account, index }))
    .sort((a, b) => {
      const aPinned = a.account.pinnedAt || (a.account.pinned ? "" : null);
      const bPinned = b.account.pinnedAt || (b.account.pinned ? "" : null);
      if (aPinned !== null && bPinned !== null) {
        return String(bPinned).localeCompare(String(aPinned))
          || a.index - b.index;
      }
      if (aPinned !== null) return -1;
      if (bPinned !== null) return 1;
      return a.index - b.index;
    })
    .map(({ account }) => account);
  return ordered.filter((account) => (
    (!flagFilter || accountFlag(account) === flagFilter)
    && (!boundOnly || account.bound || accountFlag(account))
    && (!invalidOnly || !account.tokenValid)
    && matchesProviderFilter(account, providerFilter)
    && (!needle || account.email.toLocaleLowerCase().includes(needle))
  ));
}

export function filterTwofaEntries(entries, query = "") {
  const needle = String(query || "").trim().toLocaleLowerCase();
  if (!needle) return entries;
  return entries.filter((entry) => (
    String(entry.account || "").toLocaleLowerCase().includes(needle)
    || String(entry.issuer || "").toLocaleLowerCase().includes(needle)
  ));
}

export function isOtpauthText(text) {
  return /^otpauth:\/\/totp\//i.test(String(text || "").trim());
}

export function isAndroidApp() {
  return typeof globalThis.AndroidClipboard?.copy === "function";
}

export async function checkForUpdate({ api }) {
  return api.get("/svc/check-update");
}

export function cancelAccountLoads(state) {
  accountLoads.get(state)?.controller.abort();
  accountLoads.delete(state);
}


export async function importAccounts({ api, state, accounts }) {
  const result = await api.post("/svc/accounts/import", { accounts });
  await loadAccounts({ api, state });
  return result;
}


export async function deleteAccount({ api, state, id }) {
  const result = await api.delete(`/svc/accounts/${id}`);
  await loadAccounts({ api, state });
  return result;
}


function validateIdBatch(ids, maximum, label) {
  if (!Array.isArray(ids)
      || ids.length === 0
      || ids.length > maximum
      || ids.some((id) => !Number.isSafeInteger(id) || id <= 0)
      || new Set(ids).size !== ids.length) {
    throw new Error(`${label}需包含 1–${maximum} 个不重复账号`);
  }
}


export async function deleteAccounts({ api, state, ids }) {
  validateIdBatch(ids, 1000, "批量删除");
  const result = await api.post("/svc/accounts/delete-batch", { ids });
  await loadAccounts({ api, state });
  return result;
}


export async function updateBound({ api, state, id, bound }) {
  const result = await api.patch(`/svc/accounts/${id}`, { bound });
  await loadAccounts({ api, state });
  return result;
}


export async function updateFlag({ api, state, id, flag }) {
  const result = await api.patch(`/svc/accounts/${id}`, { flag });
  await loadAccounts({ api, state });
  return result;
}

export async function updatePinned({ api, state, id, pinned }) {
  const result = await api.patch(`/svc/accounts/${id}`, { pinned });
  await loadAccounts({ api, state });
  return result;
}

export async function checkBound({ api, state, ids }) {
  validateIdBatch(ids, 20, "绑定检测");
  const result = await api.post("/svc/accounts/check-bound", { ids });
  await loadAccounts({ api, state });
  return result;
}


function accountById(state, id) {
  return state.accounts.find((account) => account.id === id);
}


function showDialog(dialog) {
  if (typeof dialog.showModal === "function") {
    dialog.showModal();
  } else {
    dialog.setAttribute("open", "");
  }
}


function closeDialog(dialog) {
  if (typeof dialog.close === "function") {
    dialog.close();
  } else {
    dialog.removeAttribute("open");
  }
}


function errorMessage(error) {
  return error instanceof Error ? error.message : "请求失败";
}


export function bootstrap(doc = document, api = new ApiClient()) {
  const root = doc.querySelector("[data-app-root]");
  if (!root) {
    return null;
  }

  const state = createState();
  const selectedIds = new Set();
  let page = 1;
  let pageSize = 100;
  let activeAccountId = null;
  let activeFolder = "inbox";
  let mailMessages = [];
  let mailPage = 1;
  let mailItemsPerPage = 20;
  let mailRequestVersion = 0;
  let verifyRequestVersion = 0;
  const refreshingIds = new Set();
  let refreshAllRunning = false;
  // While a finger/mouse is down on the account rows, re-rendering
  // would replace the very button being pressed and the browser
  // then never delivers its click ("刷新邮件有时候点击不能刷新",
  // especially during 一键刷新 when rows re-render constantly).
  // Renders requested mid-press are deferred until just after the
  // press ends and its click has been dispatched.
  let rowsPointerActive = false;
  let renderPending = false;
  let renderFlushTimer = null;
  let rowsPointerWatchdog = null;
  let boundOnly = false;
  let invalidOnly = false;
  let flagFilter = "";
  let providerFilter = "";
  let deletingInvalid = false;
  let authEpoch = 0;
  let authOperationVersion = 0;
  let logoutBarrier = Promise.resolve();
  let logoutPending = false;
  let loginPending = false;

  const loginView = doc.querySelector("#login-view");
  const dashboard = doc.querySelector("#dashboard");
  const loginForm = doc.querySelector("#login-form");
  const loginPassword = doc.querySelector("#login-password");
  const loginSubmit = loginForm.querySelector('button[type="submit"]');
  const status = doc.querySelector("#app-status");
  const rows = doc.querySelector("#account-rows");
  const search = doc.querySelector("#search-input");
  const pageSizeSelect = doc.querySelector("#page-size");
  const emailPageCount = doc.querySelector("#email-page-count");
  const pageLabel = doc.querySelector("#page-label");
  const previousPage = doc.querySelector("#previous-page");
  const nextPage = doc.querySelector("#next-page");
  const selectAll = doc.querySelector("#select-all");
  const totalStat = doc.querySelector("#total-stat");
  const boundStat = doc.querySelector("#bound-stat");
  const invalidStat = doc.querySelector("#invalid-stat");
  const totalStatCard = doc.querySelector("#total-stat-card");
  const boundStatCard = doc.querySelector("#bound-stat-card");
  const boundFilterHint = doc.querySelector("#bound-filter-hint");
  const deleteInvalidButton = doc.querySelector("#delete-invalid");
  const providerFilterButtons = [...doc.querySelectorAll("[data-provider-filter]")];
  const importDialog = doc.querySelector("#import-dialog");
  const importForm = doc.querySelector("#import-form");
  const importText = doc.querySelector("#import-text");
  const importFile = doc.querySelector("#import-file");
  const refreshAllButton = doc.querySelector("#refresh-all-mail");
  const checkUpdateButton = doc.querySelector("#check-update");
  const updateDialog = doc.querySelector("#update-dialog");
  const bottomNav = doc.querySelector("#bottom-nav");
  const bottomNavItems = [...doc.querySelectorAll("[data-nav]")];
  const settingsView = doc.querySelector("#settings-view");
  const twofaView = doc.querySelector("#twofa-view");
  const twofaList = doc.querySelector("#twofa-list");
  const twofaEmpty = doc.querySelector("#twofa-empty");
  const twofaSearch = doc.querySelector("#twofa-search");
  const twofaImportText = doc.querySelector("#twofa-import-text");
  const smsView = doc.querySelector("#sms-view");
  const smsList = doc.querySelector("#sms-list");
  const smsEmpty = doc.querySelector("#sms-empty");
  const smsSearch = doc.querySelector("#sms-search");
  const smsImportText = doc.querySelector("#sms-import-text");
  const workspace = doc.querySelector(".workspace");
  const mailDialog = doc.querySelector("#mail-dialog");
  const mailList = doc.querySelector("#mail-list");
  const mailDetail = doc.querySelector("#mail-detail");
  const mailPageLabel = doc.querySelector("#mail-page-label");
  const mailPrevious = doc.querySelector("#mail-previous");
  const mailNext = doc.querySelector("#mail-next");
  const mailKeyword = doc.querySelector("#mail-keyword");

  function closeAllDialogs() {
    for (const dialog of doc.querySelectorAll("dialog")) {
      closeDialog(dialog);
    }
  }

  function invalidateSession({ invalidateAuthOperation = true } = {}) {
    authEpoch += 1;
    if (invalidateAuthOperation) {
      authOperationVersion += 1;
    }
    api.abortAll();
    cancelAccountLoads(state);
    mailRequestVersion += 1;
    verifyRequestVersion += 1;
    activeAccountId = null;
    mailMessages = [];
    selectedIds.clear();
    refreshingIds.clear();
    refreshAllRunning = false;
    boundOnly = false;
    invalidOnly = false;
    flagFilter = "";
    providerFilter = "";
    deletingInvalid = false;
    state.setAccounts([]);
    importText.value = "";
    importFile.value = "";
    mailKeyword.value = "";
    mailList.replaceChildren();
    mailDetail.replaceChildren();
    closeAllDialogs();
    showAuthenticated(false);
    renderAccounts();
    return authEpoch;
  }

  function showAuthenticated(authenticated) {
    loginView.hidden = authenticated;
    dashboard.hidden = !authenticated;
  }

  function filteredAccounts() {
    return filterAccounts(state.accounts, {
      boundOnly,
      invalidOnly,
      providerFilter,
      flagFilter,
      query: search.value,
    });
  }

  function renderAccounts() {
    if (rowsPointerActive) {
      renderPending = true;
      return;
    }
    renderAccountsNow();
  }

  function renderAccountsNow() {
    renderPending = false;
    const accounts = state.accounts;
    const filtered = filteredAccounts();
    const pagination = paginate(filtered, page, pageSize);
    page = pagination.page;
    pageSize = pagination.pageSize;
    renderAccountRows(
      rows,
      pagination.items,
      selectedIds,
      refreshingIds,
      flagFilter === "red" ? "暂无未完成邮箱"
        : flagFilter === "green" ? "暂无已完成邮箱"
          : providerFilter
            ? `暂无 ${PROVIDER_FILTERS[providerFilter].label} 邮箱`
            : invalidOnly ? "暂无令牌失效的邮箱"
              : boundOnly ? "暂无已经绑定的邮箱" : "没有匹配的账号",
    );
    if (emailPageCount) {
      emailPageCount.textContent = `（本页 ${pagination.items.length} 个）`;
    }
    if (pageSizeSelect) {
      pageSizeSelect.value = String(pageSize);
    }
    pageLabel.textContent = `${pagination.page} / ${pagination.totalPages}`;
    previousPage.disabled = pagination.page <= 1;
    nextPage.disabled = pagination.page >= pagination.totalPages;
    const boundCount = accounts.filter((account) => accountFlag(account)).length;
    const invalidCount = accounts.filter((account) => !account.tokenValid).length;
    totalStat.textContent = String(accounts.length);
    for (const button of providerFilterButtons) {
      const key = button.dataset.providerFilter;
      const count = accounts.filter(
        (account) => matchesProviderFilter(account, key),
      ).length;
      const countNode = button.querySelector(".provider-filter-count");
      if (countNode) {
        countNode.textContent = String(count);
      }
      const isActive = key === ""
        ? providerFilter === "" && !boundOnly && !invalidOnly && !flagFilter
        : providerFilter === key;
      button.classList.toggle("is-active", isActive);
      button.setAttribute("aria-pressed", String(isActive));
    }
    boundStat.textContent = String(boundCount);
    for (const color of ["red", "green"]) {
      const button = doc.querySelector(`#flag-filter-${color}`);
      if (button) {
        const count = accounts.filter(
          (account) => accountFlag(account) === color,
        ).length;
        const countNode = button.querySelector(".flag-filter-count");
        if (countNode) countNode.textContent = String(count);
        button.classList.toggle("is-active", flagFilter === color);
        button.setAttribute("aria-pressed", String(flagFilter === color));
      }
    }
    invalidStat.textContent = String(invalidCount);
    if (boundStatCard) {
      boundStatCard.classList.toggle("is-active", boundOnly);
      boundStatCard.setAttribute("aria-pressed", String(boundOnly));
      boundStatCard.title = boundOnly
        ? "正在只显示已经绑定的邮箱，点击显示全部"
        : "点击只显示已经绑定的邮箱，再点一次显示全部";
    }
    if (boundFilterHint) {
      boundFilterHint.textContent = boundOnly
        ? "正在只看已绑定，再点显示全部"
        : "点击只看已绑定";
    }
    if (deleteInvalidButton) {
      deleteInvalidButton.disabled = deletingInvalid || invalidCount === 0;
      deleteInvalidButton.textContent = deletingInvalid
        ? "正在删除失效令牌…"
        : "一键删除失效令牌";
      deleteInvalidButton.title = invalidCount > 0
        ? `删除全部 ${invalidCount} 个令牌失效账号`
        : "暂无令牌失效账号";
    }
    const visibleIds = new Set(accounts.map((account) => account.id));
    for (const id of selectedIds) {
      if (!visibleIds.has(id)) {
        selectedIds.delete(id);
      }
    }
    selectAll.checked = pagination.items.length > 0
      && pagination.items.every((account) => selectedIds.has(account.id));
    if (refreshAllButton) {
      refreshAllButton.disabled = refreshAllRunning;
      refreshAllButton.textContent = refreshAllRunning
        ? "一键刷新中…"
        : "一键刷新邮件";
    }
  }

  let lastUpdateResult = null;
  async function runUpdateCheck({ manual = false } = {}) {
    try {
      const result = await checkForUpdate({ api });
      const versionNode = doc.querySelector("#settings-version");
      if (versionNode && result.currentVersion) {
        versionNode.textContent = result.currentVersion;
      }
      lastUpdateResult = result;
      if (result.updateAvailable
        && (manual || uiSettings.dismissedUpdate !== result.latestVersion)) {
        showUpdateDialog(result);
      } else if (manual) {
        setStatus(
          status,
          `已是最新版本（${result.currentVersion || result.latestVersion}）`,
          "success",
        );
      }
      return result;
    } catch (error) {
      if (manual) {
        setStatus(status, errorMessage(error), "error");
      }
      return null;
    }
  }

  checkUpdateButton?.addEventListener("click", () => {
    runUpdateCheck({ manual: true });
  });
  let updateDownloading = false;
  function showUpdateDialog(result) {
    if (!updateDialog) return;
    doc.querySelector("#update-title").textContent =
      `发现新版本 ${result.latestVersion}`;
    const sizeText = result.size
      ? ` · 安装包 ${(result.size / 1048576).toFixed(1)} MB`
      : "";
    doc.querySelector("#update-meta").textContent =
      `当前 ${result.currentVersion}${sizeText} · 直连 GitHub`
      + (result.sha256 ? "（SHA-256 校验）" : "");
    doc.querySelector("#update-notes").textContent =
      result.notes || "本次更新包含功能改进与问题修复。";
    doc.querySelector("#update-progress-wrap").hidden = true;
    const start = doc.querySelector("#update-start");
    start.textContent = "更新";
    start.disabled = false;
    doc.querySelector("#update-later").hidden = false;
    doc.querySelector("#update-ignore").hidden = false;
    showDialog(updateDialog);
  }

  doc.querySelector("#update-later")?.addEventListener("click", () => {
    closeDialog(updateDialog);
  });
  doc.querySelector("#update-ignore")?.addEventListener("click", () => {
    if (lastUpdateResult?.latestVersion) {
      uiSettings.dismissedUpdate = lastUpdateResult.latestVersion;
      saveUiSettings();
    }
    closeDialog(updateDialog);
  });
  doc.querySelector("#update-start")?.addEventListener("click", async () => {
    const start = doc.querySelector("#update-start");
    if (updateDownloading) {
      await api.post("/svc/download-update/cancel", {}).catch(() => {});
      return;
    }
    if (!lastUpdateResult?.downloadUrl) return;
    updateDownloading = true;
    start.textContent = "取消下载";
    doc.querySelector("#update-later").hidden = true;
    doc.querySelector("#update-ignore").hidden = true;
    const wrap = doc.querySelector("#update-progress-wrap");
    const bar = doc.querySelector("#update-progress-bar");
    const text = doc.querySelector("#update-progress-text");
    wrap.hidden = false;
    try {
      await api.post("/svc/download-update", {
        url: lastUpdateResult.downloadUrl,
        sha256: lastUpdateResult.sha256 || "",
      });
      for (;;) {
        await new Promise((resolve) => setTimeout(resolve, 500));
        const progress = await api.get("/svc/download-update/progress");
        const total = progress.total || lastUpdateResult.size || 0;
        const percent = total
          ? Math.min(100, Math.round(progress.downloaded / total * 100))
          : 0;
        bar.style.width = `${percent}%`;
        text.textContent = `正在下载 ${percent}%`;
        if (progress.status === "done") {
          text.textContent = "下载完成，正在打开安装包…";
          if (typeof globalThis.AndroidUpdate?.install === "function"
            && globalThis.AndroidUpdate.install(progress.filename || "")) {
            break;
          }
          const link = doc.createElement("a");
          link.href = "/svc/download-update/file";
          link.download = progress.filename || "";
          doc.body.append(link);
          link.click();
          link.remove();
          break;
        }
        if (progress.status === "cancelled") {
          text.textContent = "已取消下载";
          break;
        }
        if (progress.status === "error") {
          text.textContent = progress.error || "下载失败，请重试";
          break;
        }
      }
    } catch (error) {
      text.textContent = errorMessage(error);
    } finally {
      updateDownloading = false;
      start.textContent = "更新";
      doc.querySelector("#update-later").hidden = false;
      doc.querySelector("#update-ignore").hidden = false;
    }
  });

  function setActiveNav(name) {
    const index = bottomNavItems.findIndex((item) => item.dataset.nav === name);
    if (bottomNav && index >= 0) {
      bottomNav.style.setProperty("--nav-index", String(index));
    }
    for (const item of bottomNavItems) {
      const active = item.dataset.nav === name;
      item.classList.toggle("is-active", active);
      item.setAttribute("aria-pressed", String(active));
    }
  }

  const uiSettings = {
    mode: "light",
    themeColor: "#17624a",
    themeName: "墨绿",
    navOpacity: 75,
    glass: "liquid",
    autoUpdate: true,
  };

  function applyUiSettings() {
    doc.body?.classList.toggle("dark", uiSettings.mode === "dark");
    doc.body?.classList.toggle("glass-liquid", uiSettings.glass === "liquid");
    doc.body?.classList.toggle("glass-frosted", uiSettings.glass === "frosted");
    doc.documentElement?.style.setProperty("--leaf", uiSettings.themeColor);
    bottomNav?.style.setProperty("--nav-alpha", `${uiSettings.navOpacity}%`);
    doc.documentElement?.style.setProperty(
      "--nav-alpha", `${uiSettings.navOpacity}%`);
    globalThis.AndroidNav?.setStyle?.(
      uiSettings.navOpacity,
      uiSettings.mode === "dark",
      uiSettings.themeColor,
      uiSettings.glass === "liquid",
    );
    for (const button of doc.querySelectorAll("[data-theme-mode]")) {
      button.classList.toggle("is-active", button.dataset.themeMode === uiSettings.mode);
    }
    for (const button of doc.querySelectorAll("[data-glass]")) {
      button.classList.toggle("is-active", button.dataset.glass === uiSettings.glass);
    }
    for (const button of doc.querySelectorAll("[data-theme-color]")) {
      button.classList.toggle(
        "is-active", button.dataset.themeColor === uiSettings.themeColor,
      );
    }
    const nameNode = doc.querySelector("#theme-color-name");
    if (nameNode) nameNode.textContent = uiSettings.themeName;
    const opacity = doc.querySelector("#nav-opacity");
    if (opacity) opacity.value = String(uiSettings.navOpacity);
    const opacityValue = doc.querySelector("#nav-opacity-value");
    if (opacityValue) opacityValue.textContent = `${uiSettings.navOpacity}%`;
    const autoToggle = doc.querySelector("#auto-update-toggle");
    if (autoToggle) autoToggle.checked = uiSettings.autoUpdate !== false;
  }

  let saveSettingsTimer = null;
  function saveUiSettings() {
    applyUiSettings();
    clearTimeout(saveSettingsTimer);
    saveSettingsTimer = setTimeout(() => {
      api.post("/svc/ui-settings", uiSettings).catch(() => {});
    }, 300);
  }
  async function loadUiSettings() {
    try {
      Object.assign(uiSettings, (await api.get("/svc/ui-settings")) || {});
      applyUiSettings();
    } catch { /* keep defaults */ }
  }

  for (const button of doc.querySelectorAll("[data-theme-mode]")) {
    button.addEventListener("click", () => {
      uiSettings.mode = button.dataset.themeMode;
      saveUiSettings();
    });
  }
  for (const button of doc.querySelectorAll("[data-glass]")) {
    button.addEventListener("click", () => {
      uiSettings.glass = button.dataset.glass;
      saveUiSettings();
    });
  }
  for (const button of doc.querySelectorAll("[data-theme-color]")) {
    button.addEventListener("click", () => {
      uiSettings.themeColor = button.dataset.themeColor;
      uiSettings.themeName = button.dataset.themeName;
      saveUiSettings();
    });
  }
  doc.querySelector("#nav-opacity")?.addEventListener("input", (event) => {
    uiSettings.navOpacity = Number(event.target.value);
    saveUiSettings();
  });
  doc.querySelector("#auto-update-toggle")?.addEventListener("change", (event) => {
    uiSettings.autoUpdate = event.target.checked;
    saveUiSettings();
  });
  applyUiSettings();


  // --- 2FA module: independent from mailbox accounts ---
  let twofaEntries = [];
  let twofaFetchedAt = 0;
  let twofaTimer = null;

  function renderTwofa() {
    if (!twofaList) return;
    const visible = filterTwofaEntries(twofaEntries, twofaSearch?.value);
    twofaList.replaceChildren();
    if (twofaEmpty) twofaEmpty.hidden = visible.length > 0;
    for (const entry of visible) {
      const row = doc.createElement("div");
      row.className = "twofa-row";
      const account = doc.createElement("span");
      account.className = "twofa-account";
      account.textContent = entry.account;
      if (entry.issuer) {
        const issuer = doc.createElement("span");
        issuer.className = "twofa-issuer";
        issuer.textContent = entry.issuer;
        account.append(issuer);
      }
      const code = doc.createElement("button");
      code.type = "button";
      code.className = "twofa-code";
      code.dataset.twofaCode = entry.code || "";
      code.textContent = entry.code || "------";
      code.title = "点击复制动态验证码";
      code.addEventListener("click", async () => {
        if (!entry.code) return;
        try {
          await copyText(entry.code);
          setStatus(status, `2FA 验证码已复制：${entry.account}`, "success");
        } catch {
          setStatus(status, "复制失败，请手动复制验证码", "error");
        }
      });
      const remaining = doc.createElement("span");
      remaining.className = "twofa-remaining";
      remaining.dataset.twofaRemaining = String(entry.id);
      remaining.textContent = `${entry.remaining} 秒`;
      const remove = doc.createElement("button");
      remove.type = "button";
      remove.className = "twofa-delete";
      remove.textContent = "删除";
      remove.addEventListener("click", async () => {
        try {
          await api.delete(`/svc/twofa/${entry.id}`);
          setStatus(status, `已删除 2FA：${entry.account}`, "success");
          await loadTwofa();
        } catch (error) {
          setStatus(status, errorMessage(error), "error");
        }
      });
      row.append(account, code, remaining, remove);
      twofaList.append(row);
    }
  }

  async function loadTwofa() {
    try {
      const data = await api.get("/svc/twofa");
      twofaEntries = data.entries || [];
      twofaFetchedAt = Date.now();
      renderTwofa();
    } catch (error) {
      setStatus(status, errorMessage(error), "error");
    }
  }

  function startTwofaTimer() {
    stopTwofaTimer();
    twofaTimer = setInterval(() => {
      if (!twofaView || twofaView.hidden) return;
      const elapsed = Math.floor((Date.now() - twofaFetchedAt) / 1000);
      let expired = false;
      for (const entry of twofaEntries) {
        const left = entry.remaining - elapsed;
        if (left <= 0) expired = true;
        const node = twofaList?.querySelector(
          `[data-twofa-remaining="${entry.id}"]`);
        if (node) node.textContent = `${Math.max(left, 0)} 秒`;
      }
      if (expired) loadTwofa();
    }, 1000);
  }

  function stopTwofaTimer() {
    if (twofaTimer) clearInterval(twofaTimer);
    twofaTimer = null;
  }

  function showTwofa(show) {
    if (twofaView) twofaView.hidden = !show;
    if (show) {
      if (workspace) workspace.hidden = true;
      if (settingsView) settingsView.hidden = true;
      if (smsView) smsView.hidden = true;
      stopSmsAutoRefresh();
      loadTwofa();
      startTwofaTimer();
      doc.defaultView?.scrollTo({ top: 0 });
    } else {
      stopTwofaTimer();
      stopTwofaScan();
    }
  }

  twofaSearch?.addEventListener("input", renderTwofa);
  doc.querySelector("#twofa-import")?.addEventListener("click", async () => {
    const text = twofaImportText?.value || "";
    if (!text.trim()) {
      setStatus(status, "先粘贴 账号----密钥 再导入", "error");
      return;
    }
    try {
      const result = await api.post("/svc/twofa/import", { text });
      if (twofaImportText) twofaImportText.value = "";
      const failed = result.errors?.length || 0;
      setStatus(
        status,
        failed
          ? `2FA 已导入 ${result.imported} 条，${failed} 行格式不对已跳过`
          : `2FA 已导入 ${result.imported} 条`,
        failed ? "error" : "success",
      );
      await loadTwofa();
    } catch (error) {
      setStatus(status, errorMessage(error), "error");
    }
  });

  // --- 2FA QR scanning (camera + image), jsQR bundled locally ---
  let twofaStream = null;
  let twofaScanTimer = null;

  function decodeQrFromCanvas(canvas) {
    const decoder = globalThis.jsQR;
    if (typeof decoder !== "function" || !canvas.width) return null;
    const context = canvas.getContext("2d", { willReadFrequently: true });
    const image = context.getImageData(0, 0, canvas.width, canvas.height);
    const result = decoder(image.data, canvas.width, canvas.height);
    return result?.data || null;
  }

  async function importScannedTwofa(text) {
    const result = await api.post("/svc/twofa/import", { text });
    setStatus(status, `扫描添加成功，已导入 ${result.imported} 条 2FA`, "success");
    await loadTwofa();
  }

  function stopTwofaScan() {
    if (twofaScanTimer) clearInterval(twofaScanTimer);
    twofaScanTimer = null;
    twofaStream?.getTracks().forEach((track) => track.stop());
    twofaStream = null;
    const video = doc.querySelector("#twofa-video");
    if (video) video.srcObject = null;
    const box = doc.querySelector("#twofa-scan-box");
    if (box) box.hidden = true;
  }

  // Android native scanner callbacks (Camera2 + ZXing in the shell;
  // WebView getUserMedia proved unreliable on freddy's phone).
  globalThis.__xmailScanResult = async (text) => {
    if (!isOtpauthText(text)) {
      setStatus(status, "扫到的不是 2FA 二维码，请重新扫描 otpauth 二维码", "error");
      return;
    }
    try {
      await importScannedTwofa(String(text).trim());
    } catch (error) {
      setStatus(status, errorMessage(error), "error");
    }
  };
  globalThis.__xmailScanError = (code) => {
    if (code === "denied") {
      setStatus(
        status,
        "相机权限被拒绝：请允许相机权限后，再点「扫描添加」",
        "error",
      );
    } else if (code === "denied-permanent") {
      setStatus(
        status,
        "相机权限已被系统关闭：请到系统设置里给 X邮箱开启相机权限，或改用粘贴导入",
        "error",
      );
      if (globalThis.confirm?.(
        "相机权限已被关闭，打开系统设置给 X邮箱开启相机权限？",
      )) {
        globalThis.AndroidScan?.openSettings?.();
      }
    } else if (code === "no-camera") {
      setStatus(status, "这台设备没有可用摄像头，请改用粘贴导入 2FA", "error");
    } else {
      setStatus(
        status,
        "相机打开失败，请重试扫描，或改用粘贴导入 2FA",
        "error",
      );
    }
  };

  async function startTwofaScan() {
    // Android: native scanner (permission prompt, then viewfinder).
    if (typeof globalThis.AndroidScan?.start === "function") {
      setStatus(status, "正在打开相机…", "success");
      globalThis.AndroidScan.start();
      return;
    }
    const box = doc.querySelector("#twofa-scan-box");
    const video = doc.querySelector("#twofa-video");
    const scanStatus = doc.querySelector("#twofa-scan-status");
    if (!navigator.mediaDevices?.getUserMedia || !video) {
      setStatus(status, "这台设备没有可用摄像头，请改用粘贴导入 2FA", "error");
      return;
    }
    try {
      twofaStream = await navigator.mediaDevices.getUserMedia({
        video: { facingMode: "environment" },
        audio: false,
      });
    } catch (error) {
      const name = error?.name || "";
      if (name === "NotAllowedError" || name === "SecurityError") {
        setStatus(
          status,
          "相机权限被拒绝：请在浏览器/系统设置里允许相机权限后，再点「扫描添加」",
          "error",
        );
      } else if (name === "NotFoundError" || name === "OverconstrainedError") {
        setStatus(status, "没有找到摄像头，请改用粘贴导入 2FA", "error");
      } else if (name === "NotReadableError" || name === "AbortError") {
        setStatus(
          status,
          "摄像头被占用或打开失败，请关掉其他用相机的应用后重试",
          "error",
        );
      } else {
        setStatus(
          status,
          `扫码失败（${name || "未知错误"}），请重试或改用粘贴导入 2FA`,
          "error",
        );
      }
      return;
    }
    if (box) box.hidden = false;
    if (scanStatus) scanStatus.textContent = "把 2FA 二维码对准取景框";
    video.srcObject = twofaStream;
    await video.play().catch(() => {});
    const canvas = doc.createElement("canvas");
    let handling = false;
    twofaScanTimer = setInterval(async () => {
      if (handling || !video.videoWidth) return;
      canvas.width = video.videoWidth;
      canvas.height = video.videoHeight;
      canvas.getContext("2d").drawImage(video, 0, 0);
      const text = decodeQrFromCanvas(canvas);
      if (!text) return;
      if (!isOtpauthText(text)) {
        if (scanStatus) {
          scanStatus.textContent =
            "扫到的不是 2FA 二维码，请对准 otpauth 二维码，或点取消扫描";
        }
        return;
      }
      handling = true;
      stopTwofaScan();
      try {
        await importScannedTwofa(text.trim());
      } catch (error) {
        setStatus(status, errorMessage(error), "error");
      }
    }, 250);
  }

  doc.querySelector("#twofa-scan")?.addEventListener("click", startTwofaScan);
  doc.querySelector("#twofa-scan-cancel")
    ?.addEventListener("click", stopTwofaScan);
  doc.querySelector("#twofa-image")?.addEventListener("click", () => {
    doc.querySelector("#twofa-image-file")?.click();
  });
  doc.querySelector("#twofa-image-file")
    ?.addEventListener("change", async (event) => {
      const file = event.target.files?.[0];
      event.target.value = "";
      if (!file) return;
      try {
        const bitmap = await createImageBitmap(file);
        const scale = Math.min(1, 1600 / Math.max(bitmap.width, bitmap.height));
        const canvas = doc.createElement("canvas");
        canvas.width = Math.round(bitmap.width * scale);
        canvas.height = Math.round(bitmap.height * scale);
        canvas.getContext("2d").drawImage(bitmap, 0, 0, canvas.width, canvas.height);
        const text = decodeQrFromCanvas(canvas);
        if (!text) {
          setStatus(status, "图片里没识别到二维码，请换一张清晰的截图", "error");
        } else if (!isOtpauthText(text)) {
          setStatus(status, "图片里的二维码不是 2FA 二维码", "error");
        } else {
          await importScannedTwofa(text.trim());
        }
      } catch (error) {
        setStatus(status, errorMessage(error), "error");
      }
    });

  // PC entry: topbar 2FA button toggles the same view.
  doc.querySelector("#open-twofa")?.addEventListener("click", (event) => {
    const show = twofaView?.hidden !== false;
    showTwofa(show);
    if (!show && workspace) workspace.hidden = false;
    event.currentTarget.textContent = show ? "返回邮箱" : "2FA";
    const smsButton = doc.querySelector("#open-sms");
    if (smsButton) smsButton.textContent = "接码";
  });


  // --- 接码 module: independent from mailbox accounts and 2FA ---
  let smsEntries = [];
  const smsSelected = new Set();
  let smsAutoTimer = null;
  let smsRefreshing = false;

  function renderSms() {
    if (!smsList) return;
    const needle = (smsSearch?.value || "").trim().toLocaleLowerCase();
    const visible = smsEntries.filter((entry) =>
      !needle || entry.phone.toLocaleLowerCase().includes(needle));
    smsList.replaceChildren();
    if (smsEmpty) smsEmpty.hidden = visible.length > 0;
    for (const entry of visible) {
      const row = doc.createElement("div");
      row.className = "twofa-row sms-row";
      const check = doc.createElement("input");
      check.type = "checkbox";
      check.checked = smsSelected.has(entry.id);
      check.setAttribute("aria-label", `选择 ${entry.phone}`);
      check.addEventListener("change", () => {
        if (check.checked) smsSelected.add(entry.id);
        else smsSelected.delete(entry.id);
      });
      const phone = doc.createElement("button");
      phone.type = "button";
      phone.className = "sms-phone";
      phone.textContent = entry.phone;
      phone.title = "点击复制手机号";
      phone.addEventListener("click", async () => {
        try {
          await copyText(entry.phone);
          setStatus(status, `手机号已复制：${entry.phone}`, "success");
        } catch {
          setStatus(status, "复制失败，请手动复制手机号", "error");
        }
      });
      const code = doc.createElement("button");
      code.type = "button";
      code.className = "twofa-code";
      code.textContent = entry.code || "未收到";
      code.title = "点击复制验证码";
      code.addEventListener("click", async () => {
        if (!entry.code) return;
        try {
          await copyText(entry.code);
          setStatus(status, `接码验证码已复制：${entry.phone}`, "success");
        } catch {
          setStatus(status, "复制失败，请手动复制验证码", "error");
        }
      });
      const time = doc.createElement("span");
      time.className = "sms-time";
      time.textContent = entry.receivedAt || "";
      const refresh = doc.createElement("button");
      refresh.type = "button";
      refresh.className = "button button-quiet";
      refresh.textContent = "刷新";
      refresh.addEventListener("click", () => refreshSmsOne(entry.id));
      const remove = doc.createElement("button");
      remove.type = "button";
      remove.className = "twofa-delete";
      remove.textContent = "删除";
      remove.addEventListener("click", async () => {
        try {
          await api.delete(`/svc/sms/${entry.id}`);
          smsSelected.delete(entry.id);
          setStatus(status, `已删除接码：${entry.phone}`, "success");
          await loadSms();
        } catch (error) {
          setStatus(status, errorMessage(error), "error");
        }
      });
      row.append(check, phone, code, time, refresh, remove);
      if (entry.error) {
        const error = doc.createElement("span");
        error.className = "sms-error";
        error.textContent = entry.error;
        row.append(error);
      } else if (entry.content) {
        const content = doc.createElement("span");
        content.className = "sms-content";
        content.textContent = entry.content;
        content.title = entry.content;
        row.append(content);
      }
      smsList.append(row);
    }
  }

  async function loadSms() {
    try {
      const data = await api.get("/svc/sms");
      smsEntries = data.entries || [];
      renderSms();
    } catch (error) {
      setStatus(status, errorMessage(error), "error");
    }
  }

  async function refreshSmsOne(id) {
    try {
      const entry = await api.post(`/svc/sms/${id}/refresh`, {});
      const index = smsEntries.findIndex((item) => item.id === id);
      if (index >= 0) smsEntries[index] = entry;
      renderSms();
      return entry;
    } catch (error) {
      setStatus(status, errorMessage(error), "error");
      return null;
    }
  }

  async function refreshSmsMany(ids, label) {
    if (smsRefreshing || !ids.length) return;
    smsRefreshing = true;
    let done = 0;
    let withCode = 0;
    let failed = 0;
    const queue = [...ids];
    async function worker() {
      while (queue.length) {
        const id = queue.shift();
        const entry = await refreshSmsOne(id);
        done += 1;
        if (entry?.code) withCode += 1;
        if (entry?.error) failed += 1;
        setStatus(status, `${label} ${done}/${ids.length}…`);
      }
    }
    try {
      await Promise.all([worker(), worker(), worker()]);
      setStatus(
        status,
        `${label}完成：${done} 条，${withCode} 条有验证码`
          + (failed ? `，${failed} 条失败` : ""),
        failed ? "error" : "success",
      );
    } finally {
      smsRefreshing = false;
    }
  }

  function startSmsAutoRefresh() {
    stopSmsAutoRefresh();
    smsAutoTimer = setInterval(() => {
      if (!smsView || smsView.hidden) return;
      if (!doc.querySelector("#sms-auto-refresh")?.checked) return;
      const pending = smsEntries.filter((entry) => !entry.code)
        .map((entry) => entry.id);
      if (pending.length) refreshSmsMany(pending, "自动刷新接码");
    }, 10000);
  }

  function stopSmsAutoRefresh() {
    if (smsAutoTimer) clearInterval(smsAutoTimer);
    smsAutoTimer = null;
  }

  function showSms(show) {
    if (smsView) smsView.hidden = !show;
    if (show) {
      if (workspace) workspace.hidden = true;
      if (settingsView) settingsView.hidden = true;
      showTwofa(false);
      loadSms();
      startSmsAutoRefresh();
      doc.defaultView?.scrollTo({ top: 0 });
    } else {
      stopSmsAutoRefresh();
    }
  }

  smsSearch?.addEventListener("input", renderSms);
  doc.querySelector("#sms-select-all")?.addEventListener("change", (event) => {
    const needle = (smsSearch?.value || "").trim().toLocaleLowerCase();
    for (const entry of smsEntries) {
      if (needle && !entry.phone.toLocaleLowerCase().includes(needle)) {
        continue;
      }
      if (event.target.checked) smsSelected.add(entry.id);
      else smsSelected.delete(entry.id);
    }
    renderSms();
  });
  doc.querySelector("#sms-import")?.addEventListener("click", async () => {
    const text = smsImportText?.value || "";
    if (!text.trim()) {
      setStatus(status, "先粘贴 手机号----API链接 再导入", "error");
      return;
    }
    try {
      const result = await api.post("/svc/sms/import", { text });
      if (smsImportText) smsImportText.value = "";
      const failed = result.errors?.length || 0;
      setStatus(
        status,
        failed
          ? `接码已导入 ${result.imported} 条，${failed} 行格式不对已跳过`
          : `接码已导入 ${result.imported} 条`,
        failed ? "error" : "success",
      );
      await loadSms();
    } catch (error) {
      setStatus(status, errorMessage(error), "error");
    }
  });
  doc.querySelector("#sms-refresh-all")?.addEventListener("click", () => {
    refreshSmsMany(smsEntries.map((entry) => entry.id), "一键刷新接码");
  });
  doc.querySelector("#sms-delete-selected")
    ?.addEventListener("click", async () => {
      if (!smsSelected.size) {
        setStatus(status, "先勾选要删除的接码条目", "error");
        return;
      }
      try {
        const result = await api.post("/svc/sms/delete-batch", {
          ids: [...smsSelected],
        });
        smsSelected.clear();
        setStatus(status, `已批量删除 ${result.deleted} 条接码`, "success");
        await loadSms();
      } catch (error) {
        setStatus(status, errorMessage(error), "error");
      }
    });
  doc.querySelector("#open-sms")?.addEventListener("click", (event) => {
    const show = smsView?.hidden !== false;
    showSms(show);
    if (!show && workspace) workspace.hidden = false;
    event.currentTarget.textContent = show ? "返回邮箱" : "接码";
    const twofaButton = doc.querySelector("#open-twofa");
    if (twofaButton) twofaButton.textContent = "2FA";
  });

  if (bottomNav && isAndroidApp()) {
    // Native liquid-glass bar replaces the web nav in the Android app.
    bottomNav.hidden = typeof globalThis.AndroidNav?.setStyle === "function";
    // Move out of the dashboard: a transformed ancestor would break
    // position:fixed, so the bar must hang directly off <body> to
    // truly float above every page (including 设置).
    doc.body?.append(bottomNav);
    doc.body?.classList.add("has-bottom-nav");
    if (doc.body) doc.body.dataset.navView = "all";
    globalThis.__xmailSelectNav = (name) => selectNav(name);
    function selectNav(name) {
        setActiveNav(name);
        if (doc.body) doc.body.dataset.navView = name;
        const showSettings = name === "mine";
        if (name === "2fa") {
          showTwofa(true);
          return;
        }
        if (name === "sms") {
          showSms(true);
          return;
        }
        showTwofa(false);
        showSms(false);
        if (settingsView) settingsView.hidden = !showSettings;
        if (workspace) workspace.hidden = showSettings;
        if (showSettings) {
          doc.defaultView?.scrollTo({ top: 0 });
          return;
        }
        if (name === "all") {
          boundOnly = false;
          invalidOnly = false;
          flagFilter = "";
          providerFilter = "";
          page = 1;
          renderAccounts();
          doc.defaultView?.scrollTo({ top: 0, behavior: "smooth" });
        } else if (name === "bound") {
          // 已绑定 tab shows red + green flag accounts together.
          boundOnly = true;
          invalidOnly = false;
          flagFilter = "";
          page = 1;
          renderAccounts();
          doc.querySelector(".account-panel")?.scrollIntoView({ behavior: "smooth" });
        } else if (name === "invalid") {
          invalidOnly = true;
          boundOnly = false;
          flagFilter = "";
          page = 1;
          renderAccounts();
          doc.querySelector(".account-panel")?.scrollIntoView({ behavior: "smooth" });
        }
    }
    for (const item of bottomNavItems) {
      item.addEventListener("click", () => {
        if (navDragMoved) return;
        selectNav(item.dataset.nav);
      });
    }
    // Slide across the bar to choose, like MicMask: the indicator
    // follows the finger and the tab under it selects on release.
    let navDragMoved = false;
    let navDragIndex = null;
    const navIndexFromEvent = (event) => {
      const rect = bottomNav.getBoundingClientRect();
      const ratio = (event.clientX - rect.left) / rect.width;
      return Math.min(
        bottomNavItems.length - 1,
        Math.max(0, Math.floor(ratio * bottomNavItems.length)),
      );
    };
    bottomNav.addEventListener("pointerdown", (event) => {
      navDragMoved = false;
      navDragIndex = navIndexFromEvent(event);
      bottomNav.setPointerCapture?.(event.pointerId);
      bottomNav.classList.add("is-pressing");
    });
    bottomNav.addEventListener("pointermove", (event) => {
      if (navDragIndex === null || !(event.buttons & 1)) return;
      const rect = bottomNav.getBoundingClientRect();
      const ratio = Math.min(1, Math.max(0,
        (event.clientX - rect.left) / rect.width));
      const fractional = ratio * bottomNavItems.length - 0.5;
      if (Math.abs(fractional - navDragIndex) > 0.25) navDragMoved = true;
      if (!navDragMoved) return;
      bottomNav.classList.add("is-dragging");
      bottomNav.style.setProperty(
        "--nav-index",
        String(Math.min(bottomNavItems.length - 1, Math.max(0, fractional))),
      );
      navDragIndex = navIndexFromEvent(event);
      for (const [i, item] of bottomNavItems.entries()) {
        item.classList.toggle("is-active", i === navDragIndex);
      }
    });
    const finishNavDrag = () => {
      if (navDragIndex === null) return;
      const index = navDragIndex;
      navDragIndex = null;
      bottomNav.classList.remove("is-dragging");
      bottomNav.classList.remove("is-pressing");
      if (navDragMoved) {
        selectNav(bottomNavItems[index].dataset.nav);
        setTimeout(() => { navDragMoved = false; }, 50);
      }
    };
    bottomNav.addEventListener("pointerup", finishNavDrag);
    bottomNav.addEventListener("pointercancel", finishNavDrag);
    for (const dialog of [importDialog]) {
      dialog?.addEventListener("close", () => {
        setActiveNav(invalidOnly ? "invalid" : boundOnly ? "bound" : "all");
      });
    }
    const delegate = (fromId, toId) => {
      doc.querySelector(fromId)?.addEventListener("click", () => {
        doc.querySelector(toId)?.click();
      });
    };
    delegate("#settings-import", "#open-import");
    delegate("#settings-check-update", "#check-update");
    delegate("#settings-google", "#open-google-settings");
    delegate("#settings-random-unbound", "#random-unbound");
    delegate("#settings-export", "#export-button");
  }

  async function refreshAccounts() {
    await loadAccounts({ api, state });
    renderAccounts();
  }

  function renderMailPage() {
    const pagination = paginate(mailMessages, mailPage, mailItemsPerPage);
    mailPage = pagination.page;
    mailItemsPerPage = pagination.pageSize;
    renderMailList(mailList, pagination.items);
    renderMailDetail(mailDetail, null);
    mailPageLabel.textContent = `${pagination.page} / ${pagination.totalPages}`;
    mailPrevious.disabled = pagination.page <= 1;
    mailNext.disabled = pagination.page >= pagination.totalPages;
  }

  function syncFolderTabs() {
    doc.querySelectorAll("[data-folder]").forEach((button) => {
      const active = button.dataset.folder === activeFolder;
      button.classList.toggle("is-active-folder", active);
      button.setAttribute("aria-pressed", String(active));
    });
  }

  function showMailLoading() {
    // Clear the previous account/folder's mail immediately: leaving it
    // on screen while loading (or after a failure) made the dialog
    // show another mailbox's mail, or a blank list on first open.
    mailMessages = [];
    mailPage = 1;
    renderMailNotice(mailList, "正在载入邮件…");
    renderMailNotice(mailDetail, "正在载入邮件…");
    mailPageLabel.textContent = "1 / 1";
    mailPrevious.disabled = true;
    mailNext.disabled = true;
    syncFolderTabs();
  }

  async function refreshMail() {
    const requestVersion = ++mailRequestVersion;
    const requestEpoch = authEpoch;
    const accountId = activeAccountId;
    const folder = activeFolder;
    showMailLoading();
    let messages;
    try {
    if (folder === "inbox") {
      const result = await api.post(
        `/svc/accounts/${accountId}/refresh-mail`,
        { includeMessages: true },
      );
      if (requestVersion !== mailRequestVersion || requestEpoch !== authEpoch) {
        return false;
      }
      messages = result.messages || [];
      state.updateAccount(accountId, {
        verificationCode: result.verificationCode || null,
        verificationCodeReceivedAt: result.verificationCodeReceivedAt || null,
        verificationCodeSender: result.verificationCodeSender || null,
        lastRefreshTime: result.lastRefreshTime || null,
        tokenValid: result.tokenValid !== false,
      });
      renderAccounts();
    } else {
      messages = await api.post(`/svc/accounts/${accountId}/mail`, {
        folder,
        limit: 100,
      });
      if (requestVersion !== mailRequestVersion || requestEpoch !== authEpoch) {
        return false;
      }
    }
    } catch (error) {
      if (requestVersion === mailRequestVersion
          && requestEpoch === authEpoch) {
        // Error inside the dialog, not only in the toast behind it:
        // a failed load must never look like an empty mailbox.
        renderMailNotice(
          mailList,
          `邮件载入失败：${errorMessage(error)}`,
          "error",
        );
        renderMailNotice(mailDetail, "请关闭后重试，或点刷新邮件再打开。");
      }
      throw error;
    }
    mailMessages = messages;
    mailPage = 1;
    renderMailPage();
    return true;
  }

  async function run(action, successMessage, expectedEpoch = authEpoch) {
    try {
      setStatus(status, "正在处理…");
      const result = await action();
      if (expectedEpoch !== authEpoch) {
        return STALE_RESULT;
      }
      setStatus(status, successMessage, "success");
      return result;
    } catch (error) {
      if (expectedEpoch !== authEpoch) {
        return STALE_RESULT;
      }
      setStatus(status, errorMessage(error), "error");
      throw error;
    }
  }

  async function copyText(text) {
    // Android app shell provides a native clipboard bridge (WebView
    // clipboard access is unreliable); absent on Windows/browser.
    if (typeof globalThis.AndroidClipboard?.copy === "function"
        && globalThis.AndroidClipboard.copy(text)) {
      return;
    }
    if (navigator.clipboard?.writeText) {
      try {
        await navigator.clipboard.writeText(text);
        return;
      } catch {
        // fall through to the textarea fallback below
      }
    }
    const textarea = doc.createElement("textarea");
    textarea.value = text;
    textarea.setAttribute("readonly", "");
    textarea.style.position = "fixed";
    textarea.style.opacity = "0";
    doc.body.append(textarea);
    textarea.select();
    try {
      if (!doc.execCommand("copy")) {
        throw new Error("copy failed");
      }
    } finally {
      textarea.remove();
    }
  }

  async function performRefreshMail(id, expectedEpoch = authEpoch) {
    if (refreshingIds.has(id)) {
      return null;
    }
    refreshingIds.add(id);
    renderAccounts();
    try {
      const result = await api.post(`/svc/accounts/${id}/refresh-mail`, {});
      if (expectedEpoch !== authEpoch) {
        return null;
      }
      state.updateAccount(id, {
        verificationCode: result.verificationCode || null,
        verificationCodeReceivedAt: result.verificationCodeReceivedAt || null,
        verificationCodeSender: result.verificationCodeSender || null,
        lastRefreshTime: result.lastRefreshTime || null,
        tokenValid: result.tokenValid !== false,
      });
      return result;
    } finally {
      refreshingIds.delete(id);
      renderAccounts();
    }
  }

  async function refreshOneMail(account) {
    const expectedEpoch = authEpoch;
    if (refreshingIds.has(account.id)) {
      // Never a silent no-op: the tap did register.
      setStatus(status, `${account.email} 正在刷新中，请稍候…`);
      return;
    }
    setStatus(status, `正在刷新 ${account.email} 的邮件…`);
    try {
      const result = await performRefreshMail(account.id, expectedEpoch);
      if (!result || expectedEpoch !== authEpoch) {
        return;
      }
      setStatus(
        status,
        result.verificationCode
          ? `${account.email} 验证码：${result.verificationCode}（点击验证码可复制）`
          : `${account.email} 邮件已刷新，未找到验证码`,
        "success",
      );
    } catch (error) {
      if (expectedEpoch === authEpoch) {
        setStatus(status, `${account.email} 刷新失败：${errorMessage(error)}`, "error");
      }
    }
  }

  async function refreshAllMail() {
    if (refreshAllRunning) {
      return;
    }
    const ids = selectedIds.size > 0
      ? [...selectedIds]
      : state.accounts.map((account) => account.id);
    if (ids.length === 0) {
      setStatus(status, "请先导入账号", "error");
      return;
    }
    const expectedEpoch = authEpoch;
    refreshAllRunning = true;
    renderAccounts();
    let nextIndex = 0;
    let finished = 0;
    let succeeded = 0;
    let failed = 0;
    let withCode = 0;
    setStatus(status, `正在一键刷新邮件 0/${ids.length}…`);
    async function worker() {
      while (nextIndex < ids.length && expectedEpoch === authEpoch) {
        const id = ids[nextIndex];
        nextIndex += 1;
        try {
          const result = await performRefreshMail(id, expectedEpoch);
          if (result) {
            succeeded += 1;
            if (result.verificationCode) {
              withCode += 1;
            }
          }
        } catch {
          failed += 1;
        }
        finished += 1;
        if (expectedEpoch === authEpoch) {
          setStatus(
            status,
            `正在一键刷新邮件 ${finished}/${ids.length}`
              + `（成功 ${succeeded}，失败 ${failed}）…`,
          );
        }
      }
    }
    try {
      const workers = Math.min(3, ids.length);
      await Promise.all(Array.from({ length: workers }, () => worker()));
      if (expectedEpoch === authEpoch) {
        setStatus(
          status,
          `一键刷新完成：成功 ${succeeded} 个，失败 ${failed} 个，`
            + `获取到验证码 ${withCode} 个`,
          failed > 0 && succeeded === 0 ? "error" : "success",
        );
      }
    } finally {
      if (expectedEpoch === authEpoch) {
        refreshAllRunning = false;
      }
      renderAccounts();
    }
  }

  loginForm.addEventListener("submit", async (event) => {
    event.preventDefault();
    if (loginPending) {
      return;
    }
    loginPending = true;
    loginSubmit.disabled = true;
    const loginVersion = ++authOperationVersion;
    const suppliedPassword = loginPassword.value;
    try {
      await logoutBarrier;
      if (loginVersion !== authOperationVersion) {
        return;
      }
      const loginEpoch = authEpoch;
      const result = await api.post(
        "/svc/login",
        { password: suppliedPassword },
        { notifyUnauthorized: false },
      );
      if (loginEpoch !== authEpoch || loginVersion !== authOperationVersion) {
        return;
      }
      authEpoch += 1;
      api.setCsrfToken(result.csrfToken);
      loginPassword.value = "";
      showAuthenticated(true);
      await run(refreshAccounts, "账号已载入");
    } catch (error) {
      if (loginVersion === authOperationVersion) {
        setStatus(status, errorMessage(error), "error");
      }
    } finally {
      loginPending = false;
      loginSubmit.disabled = false;
    }
  });

  doc.querySelector("#logout-button").addEventListener("click", async () => {
    invalidateSession();
    logoutPending = true;
    const logoutRequest = api.post("/svc/logout", {});
    api.clearCsrfToken();
    const currentBarrier = logoutRequest.catch((error) => {
      if (error?.code !== "ABORTED") {
        setStatus(status, errorMessage(error), "error");
      }
    });
    logoutBarrier = currentBarrier;
    await currentBarrier;
    if (logoutBarrier === currentBarrier) {
      logoutPending = false;
    }
  });

  search.addEventListener("input", () => {
    page = 1;
    renderAccounts();
  });
  pageSizeSelect.addEventListener("change", () => {
    pageSize = Number.parseInt(pageSizeSelect.value, 10);
    page = 1;
    renderAccounts();
  });
  previousPage.addEventListener("click", () => {
    page -= 1;
    renderAccounts();
  });
  nextPage.addEventListener("click", () => {
    page += 1;
    renderAccounts();
  });
  selectAll.addEventListener("change", () => {
    for (const account of paginate(filteredAccounts(), page, pageSize).items) {
      if (selectAll.checked) {
        selectedIds.add(account.id);
      } else {
        selectedIds.delete(account.id);
      }
    }
    renderAccounts();
  });

  const syncStickyOffset = () => {
    const topbar = doc.querySelector(".topbar");
    doc.documentElement?.style.setProperty(
      "--topbar-height", `${topbar?.offsetHeight || 0}px`);
    const heading = doc.querySelector(".panel-heading");
    const filter = doc.querySelector(".filter-row");
    if (heading) {
      doc.documentElement?.style.setProperty(
        "--panel-heading-height", `${heading.offsetHeight}px`);
      doc.documentElement?.style.setProperty(
        "--sticky-header-height",
        `${doc.querySelector(".sticky-account-header")?.offsetHeight ||
          heading.offsetHeight + (filter?.offsetHeight || 0)}px`);
    }
  };
  syncStickyOffset();
  globalThis.addEventListener?.("resize", syncStickyOffset);
  if (typeof ResizeObserver !== "undefined") {
    const stickyObserver = new ResizeObserver(syncStickyOffset);
    for (const selector of [".topbar", ".sticky-account-header",
                            ".panel-heading", ".filter-row"]) {
      const element = doc.querySelector(selector);
      if (element) stickyObserver.observe(element);
    }
  }

  rows.addEventListener("change", (event) => {
    const selection = event.target.closest(".account-select");
    if (!selection) {
      return;
    }
    const id = Number(selection.dataset.accountId);
    if (selection.checked) {
      selectedIds.add(id);
    } else {
      selectedIds.delete(id);
    }
    renderAccounts();
  });

  // Track presses on the rows so renderAccounts() can defer DOM
  // replacement until the press (and its click) has completed.
  rows.addEventListener("pointerdown", () => {
    rowsPointerActive = true;
    clearTimeout(renderFlushTimer);
    clearTimeout(rowsPointerWatchdog);
    // Safety net: a lost pointerup must not freeze rendering.
    rowsPointerWatchdog = setTimeout(() => {
      rowsPointerActive = false;
      if (renderPending) {
        renderAccountsNow();
      }
    }, 5000);
  });
  for (const type of ["pointerup", "pointercancel"]) {
    // On the document, not just the rows: the finger may slide off
    // the row before lifting.
    doc.addEventListener(type, () => {
      if (!rowsPointerActive) {
        return;
      }
      rowsPointerActive = false;
      clearTimeout(rowsPointerWatchdog);
      if (renderPending) {
        // Flush after the click that follows pointerup has been
        // dispatched to the (still connected) pressed button.
        clearTimeout(renderFlushTimer);
        renderFlushTimer = setTimeout(() => {
          if (renderPending && !rowsPointerActive) {
            renderAccountsNow();
          }
        }, 60);
      }
    });
  }

  // Long-press an email (~0.5s) copies the prefix before "@";
  // short press opens mail. Marking is flag buttons only.
  // The click that follows a fired long-press must be swallowed, but
  // only that click: previously a bare boolean stayed set whenever
  // the release produced no click on the rows (finger slid off,
  // scroll cancelled the press, rows re-rendered under the finger),
  // and the next tap anywhere in the list — e.g. 刷新邮件 — was
  // silently eaten instead.
  let longPressTimer = null;
  let longPressFiredFor = null;
  let longPressStart = null;
  rows.addEventListener("pointerdown", (event) => {
    const button = event.target.closest('button[data-action="mail"]');
    if (!button) return;
    const id = Number(button.dataset.accountId);
    longPressStart = { x: event.clientX || 0, y: event.clientY || 0 };
    clearTimeout(longPressTimer);
    longPressTimer = setTimeout(async () => {
      longPressFiredFor = { id, at: Date.now() };
      const account = accountById(state, id);
      if (!account) return;
      const prefix = String(account.email || "").split("@")[0];
      if (!prefix) return;
      try {
        await copyText(prefix);
        setStatus(status, `邮箱前缀已复制：${prefix}`, "success");
      } catch {
        setStatus(status, `复制失败，请手动复制邮箱前缀：${prefix}`, "error");
      }
    }, 500);
  });
  rows.addEventListener("pointermove", (event) => {
    // Scrolling the list is not a long-press, but a fingertip is
    // not a mouse: contact jitter of 12px+ is normal on a phone,
    // and cancelling at 12px (1.6.18) killed the long-press
    // before it could fire.
    // Only a real scroll drag cancels it.
    if (
      longPressStart
      && Math.hypot(
        (event.clientX || 0) - longPressStart.x,
        (event.clientY || 0) - longPressStart.y,
      ) > 28
    ) {
      clearTimeout(longPressTimer);
      longPressStart = null;
    }
  });
  // pointerup/cancel on the document (finger may slide off the
  // row); no pointerleave -- moving across child elements must
  // not cancel a press that is still down.
  for (const type of ["pointerup", "pointercancel"]) {
    doc.addEventListener(type, () => {
      clearTimeout(longPressTimer);
      longPressStart = null;
    });
  }
  rows.addEventListener("contextmenu", (event) => {
    if (event.target.closest('button[data-action="mail"]')) {
      event.preventDefault();
    }
  });

  rows.addEventListener("click", async (event) => {
    const button = event.target.closest("button[data-action]");
    if (longPressFiredFor) {
      const fired = longPressFiredFor;
      longPressFiredFor = null;
      // Swallow only the release-click of that same email button,
      // and only if it arrives promptly; any other button (刷新邮件
      // included) always works.
      if (
        button?.dataset.action === "mail"
        && Number(button.dataset.accountId) === fired.id
        && Date.now() - fired.at < 1500
      ) {
        return;
      }
    }
    if (!button) {
      return;
    }
    const id = Number(button.dataset.accountId);
    const account = accountById(state, id);
    if (!account) {
      return;
    }
    try {
      if (button.dataset.action === "copy-email") {
        try {
          await copyText(account.email);
          setStatus(status, `邮箱已复制：${account.email}`, "success");
        } catch {
          setStatus(status, `复制失败，请手动复制邮箱：${account.email}`, "error");
        }
      } else if (button.dataset.action === "copy-code") {
        if (!account.verificationCode) {
          return;
        }
        try {
          await copyText(account.verificationCode);
          setStatus(status, `验证码已复制：${account.verificationCode}`, "success");
        } catch {
          setStatus(
            status,
            `复制失败，请手动复制验证码：${account.verificationCode}`,
            "error",
          );
        }
      } else if (button.dataset.action === "refresh-mail") {
        await refreshOneMail(account);
      } else if (button.dataset.action === "mail") {
        activeAccountId = id;
        activeFolder = "inbox";
        verifyRequestVersion += 1;
        doc.querySelector("#mail-account").textContent = account.email;
        showDialog(mailDialog);
        await run(refreshMail, "邮件已载入");
      } else if (button.dataset.action === "google-auth") {
        try {
          const result = await api.post(`/svc/accounts/${id}/google-auth-url`, {});
          window.open(result.url, "_blank");
          setStatus(status, "已打开谷歌授权页，登录并同意后回来点邮箱查邮件", "success");
        } catch (error) {
          setStatus(status, errorMessage(error), "error");
          const dialog = doc.querySelector("#google-settings-dialog");
          if (dialog) {
            showDialog(dialog);
          }
        }
      } else if (
        button.dataset.action === "flag-red"
        || button.dataset.action === "flag-green"
      ) {
        const color = button.dataset.action === "flag-red" ? "red" : "green";
        const label = color === "red" ? "未完成" : "已完成";
        const nextFlag = accountFlag(account) === color ? "" : color;
        await run(
          () => updateFlag({ api, state, id, flag: nextFlag }),
          nextFlag ? `已标记${label}` : `已取消${label}标记`,
        );
        renderAccounts();
      } else if (button.dataset.action === "toggle-pin") {
        const pinned = !(account.pinned || account.pinnedAt);
        await run(
          () => updatePinned({ api, state, id, pinned }),
          pinned ? "已置顶" : "已取消置顶",
        );
        renderAccounts();
      } else if (button.dataset.action === "toggle-bound") {
        await run(
          () => updateBound({ api, state, id, bound: !account.bound }),
          "绑定状态已更新",
        );
        renderAccounts();
      } else if (button.dataset.action === "delete") {
        await run(() => deleteAccount({ api, state, id }), "账号已删除");
        renderAccounts();
      }
    } catch {
      // The status region already contains the actionable API error.
    }
  });


  // Clicking the email at the top of the mail view copies only the
  // prefix before "@" (freddy, 2026-12-23).
  doc.querySelector("#mail-account")?.addEventListener("click", async (event) => {
    const email = event.currentTarget.textContent.trim();
    const prefix = email.split("@")[0];
    if (!prefix || !email.includes("@")) return;
    try {
      await copyText(prefix);
      setStatus(status, `邮箱前缀已复制：${prefix}`, "success");
    } catch {
      setStatus(status, `复制失败，请手动复制邮箱前缀：${prefix}`, "error");
    }
  });


  // PC windowless launcher: explicit exit from the page.
  doc.querySelector("#shutdown-button")?.addEventListener("click", async () => {
    if (!globalThis.confirm?.("退出 X邮箱？服务会停止，页面将无法刷新。")) return;
    try {
      await api.post("/svc/shutdown", {});
      setStatus(status, "X邮箱已退出，可以关闭这个页面了", "success");
    } catch (error) {
      setStatus(status, errorMessage(error), "error");
    }
  });

  doc.querySelector("#open-import").addEventListener("click", () => showDialog(importDialog));
  const googleSettingsDialog = doc.querySelector("#google-settings-dialog");
  const googleSettingsButton = doc.querySelector("#open-google-settings");
  if (googleSettingsButton && googleSettingsDialog) {
    googleSettingsButton.addEventListener("click", async () => {
      showDialog(googleSettingsDialog);
      try {
        const settings = await api.get("/svc/google-oauth/settings");
        doc.querySelector("#google-redirect-uri").textContent = settings.redirectUri;
        doc.querySelector("#google-client-id").value = settings.clientId || "";
        doc.querySelector("#google-settings-status").textContent = settings.configured
          ? "已保存，点账号行的“授权”即可"
          : "尚未保存";
      } catch {
        // Status region in the dialog stays as-is.
      }
    });
    doc.querySelector("#google-settings-form").addEventListener("submit", async (event) => {
      event.preventDefault();
      try {
        await api.post("/svc/google-oauth/settings", {
          clientId: doc.querySelector("#google-client-id").value.trim(),
          clientSecret: doc.querySelector("#google-client-secret").value.trim(),
        });
        doc.querySelector("#google-client-secret").value = "";
        doc.querySelector("#google-settings-status").textContent =
          "已保存，点账号行的“授权”即可";
        setStatus(status, "谷歌授权设置已保存", "success");
      } catch (error) {
        doc.querySelector("#google-settings-status").textContent = errorMessage(error);
      }
    });
  }
  doc.querySelectorAll("[data-close-dialog]").forEach((button) => {
    button.addEventListener("click", () => {
      const dialog = doc.querySelector(button.dataset.closeDialog);
      if (dialog === mailDialog) {
        mailRequestVersion += 1;
        verifyRequestVersion += 1;
      }
      closeDialog(dialog);
    });
  });
  const importPreview = doc.querySelector("#import-preview");
  function updateImportPreview(source) {
    if (!importPreview) {
      return;
    }
    if (!source || !source.trim()) {
      importPreview.textContent = "";
      return;
    }
    try {
      const accounts = parseImportText(source);
      const sample = accounts.slice(0, 3).map((account) => account.email).join("、");
      importPreview.textContent = `已识别 ${accounts.length} 个账号：${sample}${accounts.length > 3 ? " …" : ""}`;
    } catch (error) {
      importPreview.textContent = errorMessage(error);
    }
  }
  importText.addEventListener("input", () => updateImportPreview(importText.value));
  importFile.addEventListener("change", async () => {
    const file = importFile.files[0];
    updateImportPreview(file ? await file.text() : "");
  });
  importForm.addEventListener("submit", async (event) => {
    event.preventDefault();
    try {
      const file = importFile.files[0];
      if (file && file.size > MAX_IMPORT_BYTES) {
        throw new Error("导入文件不能超过 2 MiB");
      }
      const source = file ? await file.text() : importText.value;
      const accounts = parseImportText(source);
      await run(() => importAccounts({ api, state, accounts }), `已导入 ${accounts.length} 个账号`);
      importText.value = "";
      importFile.value = "";
      updateImportPreview("");
      page = 1;
      renderAccounts();
      closeDialog(importDialog);
    } catch (error) {
      setStatus(status, errorMessage(error), "error");
    }
  });

  doc.querySelector("#export-button").addEventListener("click", async () => {
    try {
      const blob = await run(
        () => api.post("/svc/accounts/export", undefined, { responseType: "blob" }),
        "导出文件已生成",
      );
      const objectUrl = URL.createObjectURL(blob);
      const link = doc.createElement("a");
      link.href = objectUrl;
      link.download = "accounts.jsonl";
      link.click();
      URL.revokeObjectURL(objectUrl);
    } catch {
      // The status region already contains the actionable API error.
    }
  });

  function showAllAccounts() {
    if (!boundOnly && !invalidOnly && !providerFilter && !flagFilter) {
      return;
    }
    boundOnly = false;
    invalidOnly = false;
    flagFilter = "";
    providerFilter = "";
    page = 1;
    renderAccounts();
    setStatus(status, "已显示全部账号", "success");
  }

  function toggleBoundOnly() {
    boundOnly = !boundOnly;
    invalidOnly = false;
    flagFilter = "";
    page = 1;
    renderAccounts();
    if (boundOnly) {
      const boundCount = state.accounts.filter((account) => accountFlag(account)).length;
      setStatus(
        status,
        `只显示已经绑定的邮箱（${boundCount} 个），再点一次「已经绑定」显示全部`,
        "success",
      );
    } else {
      setStatus(status, "已显示全部账号", "success");
    }
  }

  function toggleProviderFilter(key) {
    providerFilter = providerFilter === key ? "" : key;
    page = 1;
    renderAccounts();
    if (providerFilter) {
      const count = state.accounts.filter(
        (account) => matchesProviderFilter(account, providerFilter),
      ).length;
      setStatus(
        status,
        `只显示 ${PROVIDER_FILTERS[providerFilter].label} 邮箱（${count} 个），再点一次显示全部`,
        "success",
      );
    } else {
      setStatus(status, "已显示全部账号", "success");
    }
  }

  for (const button of providerFilterButtons) {
    button.addEventListener("click", (event) => {
      event.stopPropagation();
      if (button.dataset.providerFilter === "") {
        boundOnly = false;
        flagFilter = "";
        providerFilter = "";
        page = 1;
        renderAccounts();
        setStatus(status, "已显示全部账号", "success");
      } else {
        toggleProviderFilter(button.dataset.providerFilter);
      }
    });
  }

  function activateStatCard(event, action) {
    if (event.target.closest?.("button")) {
      return;
    }
    if (event.type === "click") {
      action();
    } else if (event.key === "Enter" || event.key === " ") {
      event.preventDefault();
      action();
    }
  }

  totalStatCard?.addEventListener("click", (event) => {
    activateStatCard(event, showAllAccounts);
  });
  totalStatCard?.addEventListener("keydown", (event) => {
    activateStatCard(event, showAllAccounts);
  });
  boundStatCard?.addEventListener("click", (event) => {
    activateStatCard(event, toggleBoundOnly);
  });
  boundStatCard?.addEventListener("keydown", (event) => {
    activateStatCard(event, toggleBoundOnly);
  });

  async function deleteInvalidAccounts() {
    if (deletingInvalid) {
      return;
    }
    const ids = state.accounts
      .filter((account) => !account.tokenValid)
      .map((account) => account.id);
    if (ids.length === 0) {
      setStatus(status, "暂无令牌失效账号", "success");
      return;
    }
    const confirmed = typeof globalThis.confirm === "function"
      ? globalThis.confirm(
        `确定一键删除全部 ${ids.length} 个令牌失效账号吗？删除后不能恢复。`,
      )
      : true;
    if (!confirmed) {
      return;
    }
    const expectedEpoch = authEpoch;
    deletingInvalid = true;
    renderAccounts();
    setStatus(status, `正在删除 ${ids.length} 个令牌失效账号…`);
    let deleted = 0;
    try {
      for (let index = 0; index < ids.length; index += 1000) {
        if (expectedEpoch !== authEpoch) {
          return;
        }
        const chunk = ids.slice(index, index + 1000);
        await deleteAccounts({ api, state, ids: chunk });
        deleted += chunk.length;
        for (const id of chunk) {
          selectedIds.delete(id);
        }
      }
      if (expectedEpoch === authEpoch) {
        setStatus(status, `已一键删除 ${deleted} 个令牌失效账号`, "success");
      }
    } catch (error) {
      if (expectedEpoch === authEpoch) {
        setStatus(
          status,
          deleted > 0
            ? `已删除 ${deleted} 个，剩余删除失败：${errorMessage(error)}`
            : `删除失效令牌失败：${errorMessage(error)}`,
          "error",
        );
      }
    } finally {
      if (expectedEpoch === authEpoch) {
        deletingInvalid = false;
      }
      renderAccounts();
    }
  }

  deleteInvalidButton?.addEventListener("click", deleteInvalidAccounts);

  doc.querySelector("#delete-selected").addEventListener("click", async () => {
    const ids = [...selectedIds];
    if (ids.length === 0) {
      setStatus(status, "请先选择账号", "error");
      return;
    }
    try {
      await run(() => deleteAccounts({ api, state, ids }), `已删除 ${ids.length} 个账号`);
      selectedIds.clear();
      renderAccounts();
    } catch {
      // The status region already contains the actionable API error.
    }
  });

  refreshAllButton?.addEventListener("click", refreshAllMail);

  for (const color of ["red", "green"]) {
    doc.querySelector(`#flag-filter-${color}`)?.addEventListener("click", () => {
      flagFilter = flagFilter === color ? "" : color;
      invalidOnly = false;
      page = 1;
      renderAccounts();
      const label = color === "red" ? "未完成" : "已完成";
      if (flagFilter) {
        const count = state.accounts.filter(
          (account) => accountFlag(account) === color,
        ).length;
        setStatus(
          status,
          `只显示${label}邮箱（${count} 个），再点一次「${label}」显示全部`,
          "success",
        );
      } else {
        setStatus(status, "已显示全部账号", "success");
      }
    });
  }

  doc.querySelector("#check-bound").addEventListener("click", async () => {
    const ids = [...selectedIds];
    if (ids.length === 0 || ids.length > 20) {
      setStatus(status, "绑定检测需选择 1–20 个账号", "error");
      return;
    }
    try {
      await run(() => checkBound({ api, state, ids }), "绑定检测完成");
      renderAccounts();
    } catch {
      // The status region already contains the actionable API error.
    }
  });

  doc.querySelector("#random-unbound").addEventListener("click", async () => {
    try {
      const result = await run(
        () => api.post("/svc/accounts/random-unbound", {}),
        "已随机选择未绑定账号",
      );
      if (result === STALE_RESULT) {
        return;
      }
      setStatus(status, `随机账号：${result.email}`, "success");
    } catch {
      // The status region already contains the actionable API error.
    }
  });

  doc.querySelectorAll("[data-folder]").forEach((button) => {
    button.addEventListener("click", async () => {
      activeFolder = button.dataset.folder;
      try {
        await run(refreshMail, "邮件已载入");
      } catch {
        // The status region already contains the actionable API error.
      }
    });
  });
  mailList.addEventListener("click", (event) => {
    const item = event.target.closest("[data-mail-index]");
    if (!item) {
      return;
    }
    const offset = (mailPage - 1) * mailItemsPerPage;
    const message = mailMessages[offset + Number(item.dataset.mailIndex)];
    renderMailDetail(mailDetail, {
      ...message,
      receivedAt: message.date,
      body: message.html
        ? { contentType: "html", content: message.html }
        : { contentType: "text", content: message.bodyPreview || "" },
    });
  });
  mailPrevious.addEventListener("click", () => {
    mailPage -= 1;
    renderMailPage();
  });
  mailNext.addEventListener("click", () => {
    mailPage += 1;
    renderMailPage();
  });
  doc.querySelector("#verify-code").addEventListener("click", async () => {
    const requestEpoch = authEpoch;
    const requestVersion = ++verifyRequestVersion;
    const keyword = mailKeyword.value.trim();
    const body = keyword ? { keyword, maxResults: 100 } : { maxResults: 100 };
    try {
      const result = await run(
        () => api.post(`/svc/accounts/${activeAccountId}/verify-code`, body),
        "验证码已找到",
        requestEpoch,
      );
      if (result === STALE_RESULT
          || requestEpoch !== authEpoch
          || requestVersion !== verifyRequestVersion) {
        return;
      }
      state.updateAccount(activeAccountId, {
        verificationCode: result.code,
        verificationCodeReceivedAt: result.verificationCodeReceivedAt || null,
        verificationCodeSender: result.verificationCodeSender || null,
        lastRefreshTime: result.lastRefreshTime || new Date().toISOString(),
        tokenValid: true,
      });
      renderAccounts();
      setStatus(status, `验证码：${result.code}（已显示在账号列表，点击可复制）`, "success");
    } catch {
      // The status region already contains the actionable API error.
    }
  });

  api.addEventListener("unauthorized", () => {
    invalidateSession({ invalidateAuthOperation: !logoutPending });
    api.clearCsrfToken();
    setStatus(status, "会话已失效，请重新登录", "error");
  });

  (async () => {
    const checkEpoch = authEpoch;
    const checkVersion = authOperationVersion;
    try {
      let auth;
      const injectedCsrf = doc.querySelector('meta[name="csrf-token"]')?.content;
      if (doc.querySelector('meta[name="auth-disabled"]') && injectedCsrf) {
        auth = { authenticated: true, csrfToken: injectedCsrf, authDisabled: true };
      }
      for (let attempt = 0; !auth; attempt += 1) {
        try {
          auth = await api.get("/svc/check-auth");
          break;
        } catch (error) {
          if (error?.code !== "NETWORK_ERROR") {
            throw error;
          }
          // Local server may not be up yet (or was restarted): keep
          // retrying so the page enters on its own once it is ready.
          if (attempt === 2) {
            setStatus(status, "正在连接本地服务…", "neutral");
          }
          await new Promise((resolve) => setTimeout(resolve, 2000));
        }
      }
      if (checkEpoch !== authEpoch || checkVersion !== authOperationVersion) {
        return;
      }
      if (!auth.authenticated) {
        showAuthenticated(false);
        return;
      }
      api.setCsrfToken(auth.csrfToken);
      if (auth.authDisabled) {
        const logoutButton = doc.querySelector("#logout-button");
        if (logoutButton) {
          logoutButton.hidden = true;
        }
      }
      showAuthenticated(true);
      for (let attempt = 0; ; attempt += 1) {
        try {
          await refreshAccounts();
          await loadUiSettings();
          if (uiSettings.autoUpdate !== false) {
            runUpdateCheck();
          }
          break;
        } catch (error) {
          if (!auth.authDisabled
            || (error?.code !== "NETWORK_ERROR" && error?.code !== "TIMEOUT")) {
            throw error;
          }
          setStatus(status, "正在连接本地服务…", "neutral");
          await new Promise((resolve) => setTimeout(resolve, 2000));
        }
      }
    } catch (error) {
      if (checkEpoch !== authEpoch || checkVersion !== authOperationVersion) {
        return;
      }
      showAuthenticated(false);
      setStatus(status, errorMessage(error), "error");
    }
  })();

  return { api, state, renderAccounts, refreshAccounts };
}


if (typeof document !== "undefined") {
  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", () => bootstrap());
  } else {
    bootstrap();
  }
}
