import assert from "node:assert/strict";
import { test } from "node:test";
import { Page, startServer } from "./sayfa.mjs";

// Deneme yarıda kalsa da sayfa ve sunucu kapanır; açık kalan sayfa denemenin bitmesini engellerdi.
async function using(kind, action) {
  const server = await startServer(kind);
  const pages = [];
  try {
    await action(server, (language) => {
      pages.push(new Page(server, language));
      return pages.at(-1);
    });
  } finally {
    pages.forEach((page) => page.close());
    await server.stop();
  }
}

test("işlemde üye değişince önceki üyenin hesabı seçili kalmaz", () => using("ornek", async (_, newPage) => {
  const page = newPage("tr");
  await page.login("Elif", "123456");
  const { accounts, members } = await page.api("/api/settings");
  const own = accounts.find((row) => row.owner_member_id && !row.is_kasa && row.active && row.kind !== "kredi_karti");
  const shared = accounts.find((row) => row.is_kasa && row.active);
  const other = members.find((row) => row.active && row.id !== own.owner_member_id);
  const source = page.get("transaction-account");
  await page.press("open-transaction");
  for (const type of ["expense", "income", "transfer"]) {
    page.fill("transaction-type", type);
    page.fill("transaction-member", own.owner_member_id);
    page.fill("transaction-account", own.id);
    page.fill("transaction-member", other.id);
    assert.equal(source.value, "", type);
    assert.equal(source.checkValidity(), false, type);
    assert.ok(!Array.from(source.options).some((o) => o.value === String(own.id)), type);
    assert.ok(Array.from(source.options).every((o) => {
      const account = accounts.find((a) => a.id === Number(o.value));
      return !account || !account.owner_member_id || account.is_kasa || account.owner_member_id === other.id;
    }));
  }
  page.fill("transaction-type", "expense");
  page.fill("transaction-account", shared.id);
  page.fill("transaction-member", own.owner_member_id);
  assert.equal(source.value, String(shared.id));
  await page.press("cancel-dialog");
  await page.show("transactions");
  await page.press("filter-toggle");
  const w = page.dom.window;
  const filter = page.get("filter-member");
  page.fill("filter-member", other.id);
  page.fill("filter-account", shared.id);
  w.eval("settings").members.find((m) => m.id === other.id).active = false;
  w.fillFilterOptions();
  assert.equal(filter.value, "");
  assert.equal(page.get("filter-account").value, String(shared.id));
  page.fill("filter-member", other.id);
  w.fillFilterOptions();
  assert.equal(filter.value, String(other.id));
  w.eval("settings").members = members.filter((m) => m.id !== other.id);
  w.fillFilterOptions();
  assert.equal(filter.value, "");
  page.done();
}));
