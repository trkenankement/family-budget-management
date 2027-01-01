import assert from "node:assert/strict";
import { test } from "node:test";
import { Page, startServer } from "./sayfa.mjs";

test("Yönetici tanımları Yıllık Plan'daki iki forma da gelir", async () => {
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
    await page.press("category-note");
    page.fill("settings-name", "Fon payı");
    page.fill("settings-group", group.id);
    page.fill("settings-behavior", type.id);
    await page.submit("settings-form");
    const category = (await page.api("/api/settings")).categories.find((c) => c.name === "Fon payı");
    assert.equal(category.is_family, false);
    assert.equal(category.category_type_id, type.id);
    assert.equal(category.group_name, group.name);
    await page.press("plan-year-add");
    await page.press("year-add-category");
    page.fill(page.all(".year-category-group")[0], group.id);
    page.fill(page.all(".year-category-kind")[0], type.id);
    page.done();
  } finally { page.close(); await server.stop(); }
});
