import assert from "node:assert/strict";
import { test } from "node:test";
import { Page, startServer } from "./sayfa.mjs";

test("Parametreler gelirleri tahsisten ayırır ve seçilen yılın oranını korur", async () => {
  const server = await startServer("ornek");
  const page = new Page(server, "tr");
  try {
    await page.login(server.members[0], "123456");
    await page.show("settings");
    await page.press("category-group-add");
    page.fill("settings-name", "Gelecek");
    page.fill("settings-group-order", 1);
    await page.submit("settings-form");
    await page.press("category-type-add");
    page.fill("settings-name", "Üye fonu");
    page.fill("settings-type-behavior", "investment_allocation");
    page.fill("settings-type-owner", "personal");
    await page.submit("settings-form");
    const settings = await page.api("/api/settings");
    const group = settings.category_groups.find((g) => g.name === "Gelecek");
    const type = settings.category_types.find((t) => t.name === "Üye fonu");
    await page.show("plan");
    assert.equal(page.all("#plan-allocation").length, 1);
    assert.equal(page.document.querySelectorAll("#plan-allocation").length, 1);
    assert.match(page.get("plan-allocation").textContent, /Harcanabilir bütçe/);
    await page.show("settings");
    await page.press("income-category-add");
    page.fill("settings-name", "Telif ödemesi");
    assert.equal(page.all("#settings-rate").length, 0);
    await page.submit("settings-form");
    assert.match(page.get("income-category-rows").textContent, /Telif ödemesi/);
    await page.press("category-note");
    page.fill("settings-name", "Fon payı");
    page.fill("settings-group", group.id);
    page.fill("settings-behavior", type.id);
    await page.submit("settings-form");
    const category = (await page.api("/api/settings")).categories.find((c) => c.name === "Fon payı");
    assert.equal(category.is_family, false);
    assert.equal(category.category_type_id, type.id);
    assert.equal(category.group_name, group.name);
    await page.show("plan");
    assert.doesNotMatch(page.get("plan-categories").textContent, /Telif ödemesi/);
    const year = page.get("plan-year").value;
    const before = await page.api("/api/settings");
    const row = page.all("#plan-categories tr").find((r) => r.querySelector(".plan-category") && r.querySelector("button") && r.cells[2].textContent.startsWith("%") && parseInt(r.cells[2].textContent.slice(1)) > 0);
    const original = before.categories.find((c) => c.name === row.querySelector(".plan-category").textContent);
    await page.press(row.querySelector("button"));
    assert.equal(page.get("settings-name").readOnly, true);
    assert.equal(page.all("#settings-behavior").length, 0);
    page.fill("settings-rate", "0,25");
    await page.submit("settings-form");
    const after = await page.api("/api/settings");
    assert.equal(after.year_rates[year][original.id], 25);
    for (const [other, rates] of Object.entries(before.year_rates)) {
      if (other !== year) assert.deepEqual(after.year_rates[other], rates);
    }
    assert.equal(after.categories.find((c) => c.id === original.id).rate_bp, original.rate_bp);
    await page.press("plan-year-add");
    await page.press("year-add-category");
    page.fill(page.all(".year-category-group")[0], group.id);
    page.fill(page.all(".year-category-kind")[0], type.id);
    page.done();
  } finally { page.close(); await server.stop(); }
});
