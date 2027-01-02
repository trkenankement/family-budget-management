import assert from "node:assert/strict";
import { test } from "node:test";
import { Page, startServer } from "./sayfa.mjs";

test("ekstre para birimi, rapor tutarı ve kısmi ödeme mutabakatı", async () => {
  const server = await startServer("ornek");
  const page = new Page(server, "tr");
  try {
    await page.login("Elif", "123456");
    const settings = await page.api("/api/settings");
    const me = settings.members.find(m => m.name === "Elif");
    const card = settings.accounts.find(a => a.card && a.owner_member_id === me.id && a.active && a.track_balance);
    const category = settings.categories.find(c => c.behavior === "expense" && c.active);
    assert.ok(card);
    const current = async () => (await page.api("/api/settings")).accounts.find(a => a.id === card.id);
    await page.press("open-transaction");
    page.fill("transaction-account", card.id);
    page.fill("transaction-category", category.id);
    page.fill("transaction-amount", "400");
    page.fill("transaction-description", "Ekstre testi");
    page.fill("card-unit", "USD");
    page.fill("card-native", "10");
    assert.match(page.get("card-rate").textContent, /1 USD = 40 TRY/);
    page.get("transaction-form").requestSubmit();
    await page.settle();
    const charged = await current();
    assert.equal(charged.balance_minor, card.balance_minor - 40000);
    assert.equal(charged.card.units.find(u => u.unit === "USD").debt_minor, 1000);
    await page.show("cards");
    const w = page.dom.window;
    w.eval("selectedCardId = " + card.id);
    w.renderCards();
    assert.match(page.get("card-list").textContent, /USD/);
    w.payCard(charged);
    page.fill("pay-unit", "USD");
    page.fill("pay-native", "4");
    page.fill("pay-card-amount", "164");
    page.get("pay-card-form").requestSubmit();
    await page.settle();
    const paid = await current();
    assert.equal(paid.card.units.find(u => u.unit === "USD").debt_minor, 600, page.get("pay-card-error").textContent);
    assert.equal(paid.balance_minor, card.balance_minor - 24000);
    page.done();
  } finally {
    page.close();
    await server.stop();
  }
});
