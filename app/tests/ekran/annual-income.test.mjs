import assert from "node:assert/strict";
import { test } from "node:test";
import { Page, startServer } from "./sayfa.mjs";

test("Yıllık gelir ekranı üye ve aile için on iki aylık hareketlerle mutabık", async () => {
  const server = await startServer("ornek");
  const page = new Page(server, "tr");
  try {
    await page.login(server.members[0], "123456");
    await page.show("plan");
    const year = page.get("plan-year").value;
    const records = (await page.api("/api/transactions")).filter((r) =>
      r.transaction_type === "income" && r.transaction_date.startsWith(year));
    assert.ok(records.length);
    const money = (minor) => page.dom.window.eval(`formatMoney(${minor / 100})`);
    const select = page.get("income-comparison-member");
    const check = (id) => {
      page.fill(select, id);
      const rows = page.get("income-comparison-body").rows;
      const own = records.filter((r) => !id || r.member_id === id);
      assert.equal(rows[1].cells.length, 15);
      for (let i = 1; i <= 13; i++) {
        const month = own.filter((r) => i === 13 || Number(r.transaction_date.slice(5, 7)) === i);
        const total = (items) => money(items.reduce((n,r) => n + r.amount_minor, 0));
        assert.equal(rows[1].cells[i + 1].textContent, total(month.filter((r) => !r.outside_budget)));
        assert.equal(rows[rows.length - 1].cells[i + 1].textContent, total(month));
      }
    };
    check(0);
    assert.equal(page.get("income-comparison-body").rows[0].cells[14].textContent, page.get("annual-income").textContent);
    for (const member of (await page.api("/api/settings")).members) check(member.id);
    page.done();
  } finally { page.close(); await server.stop(); }
});
