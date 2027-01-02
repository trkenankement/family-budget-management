import assert from "node:assert/strict";
import { test } from "node:test";
import { Page, startServer } from "./sayfa.mjs";

test("aynı adlı iki kartın borcu seçilen sahibin kartıyla eşleşir", async () => {
  const server = await startServer("ornek");
  const pages = [new Page(server, "tr"), new Page(server, "tr")];
  try {
    const cards = [];
    for (const [index, name] of ["Elif", "Mert"].entries()) {
      const page = pages[index];
      await page.login(name, "123456");
      const data = await page.api("/api/settings");
      const owner = data.members.find(m => m.name === name);
      const card = data.accounts.find(a => a.owner_member_id === owner.id && a.card);
      cards.push(card);
      const response = await page.send(page.dom.window, "/api/accounts/" + card.id, {
        method: "PUT", headers: {"Content-Type":"application/json"}, body: JSON.stringify({name:"Ortak isim"})
      });
      assert.equal(response.status, 200);
    }
    const page = pages[0];
    await page.open();
    await page.show("cards");
    assert.equal(page.get("card-owner").value, String(cards[0].owner_member_id));
    for (const card of cards) {
      page.fill("card-owner", card.owner_member_id);
      assert.match(page.get("card-list").textContent, /Ortak isim/);
      const debt = Math.max(0, -card.balance_minor);
      assert.equal(page.get("cards-debt").textContent, page.dom.window.eval("formatMoney(" + debt + "/100)"));
      assert.equal(page.get("cards-statement").textContent, page.dom.window.eval("formatMoney(" + card.card.remaining_minor + "/100)"));
      assert.equal(page.get("cards-available").textContent, page.dom.window.eval("formatMoney(" + card.card.available_minor + "/100)"));
    }
    page.done();
  } finally {
    pages.forEach(p => p.close());
    await server.stop();
  }
});
