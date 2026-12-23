function normalizeAccount(account) {
  return {
    id: account.id,
    email: String(account.email || ""),
    lastRefreshTime: account.lastRefreshTime || null,
    bound: Boolean(account.bound),
    boundAt: account.boundAt || null,
    tokenValid: account.tokenValid !== false,
    verificationCode: account.verificationCode
      ? String(account.verificationCode)
      : null,
    verificationCodeReceivedAt: account.verificationCodeReceivedAt || null,
    verificationCodeSender: account.verificationCodeSender || null,
  };
}


export function createState(initialAccounts = []) {
  let accounts = initialAccounts.map(normalizeAccount);

  return {
    get accounts() {
      return accounts.map((account) => ({ ...account }));
    },

    setAccounts(nextAccounts) {
      accounts = nextAccounts.map(normalizeAccount);
    },

    updateAccount(accountId, changes) {
      const index = accounts.findIndex((account) => account.id === accountId);
      if (index < 0) {
        return null;
      }
      accounts[index] = normalizeAccount({ ...accounts[index], ...changes });
      return { ...accounts[index] };
    },
  };
}
