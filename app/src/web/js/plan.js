// Yıllık Plan: yıllar, oranlar, kategori grupları ve kişisel harcama sınırları.

function formatRate(value) {
  return new Intl.NumberFormat(NUM_LOCALE, { maximumFractionDigits: 2 }).format(value);
}

const ratesTotal = (year) => categories.reduce((sum, category) => sum + Math.round(rateFor(category, year) * 100), 0) / 100;

const activePeople = () => members.filter((member) => member.active).length;

// ---- Kişisel sınır: kişisel kategorinin aylık bütçesi etkin üyelere eşit bölünür ----
// Yönetici bir üyeye sabit sınır yazdıysa o geçerlidir. Kişisel hedefte pay ocaktan beri birikir; diğerlerinde her ay yeniden başlar.
const fixedLimit = (memberId, month, categoryId) => settings.configured_limits && month === settings.today?.slice(0, 7)
  ? settings.configured_limits[memberId]?.[categoryId] ?? undefined
  : settings.fixed_limits?.[month]?.[memberId]?.[categoryId];
const memberLimit = (memberId, month, categoryId) => settings.fixed_limits?.[month]?.[memberId]?.[categoryId] ?? settings.limits?.[month]?.[categoryId];
function personalLimits(member, month = selectedMonth) {
  const since = `${month.slice(0, 4)}-01`;
  return categories.filter((category) => memberLimit(member.id, month, category.id) !== undefined).map((category) => {
    const saving = !isSpending(category);
    const yearly = saving || category.behavior === "personal_goal";
    const months = yearly ? yearMonths(Number(month.slice(0, 4))).filter((m) => m <= month) : [month];
    const limit = months.reduce((sum, m) => sum + (memberLimit(member.id, m, category.id) || 0), 0) / 100;
    const boxes = new Set((settings.accounts || []).filter((a) => a.saving_category_id === category.id && a.owner_member_id === member.id).map((a) => a.id));
    const spent = saving ? transactions.filter((t) => t.type === "transfer" && t.memberId === member.id && months.includes(t.date.slice(0, 7)))
      .reduce((sum, t) => sum + t.amount * (Number(boxes.has(t.targetAccountId)) - Number(boxes.has(t.accountId))), 0)
      : transactions.filter((t) => t.type === "expense" && !t.family && t.memberId === member.id && t.categoryId === category.id
      && t.date.slice(0, 7) <= month && t.date.slice(0, 7) >= (yearly ? since : month)).reduce((sum, t) => sum + t.amount, 0);
    return { category, yearly, limit, spent, left: Math.round((limit - spent) * 100) / 100 };
  });
}

byId("income-comparison-member").addEventListener("change", () => renderIncomeComparison(planYear()));

function renderIncomeComparison(year) {
  const panel = byId("income-comparison");
  panel.hidden = !sees("budget") || members.some((m) => m.income_hidden);
  const body = byId("income-comparison-body");
  const select = byId("income-comparison-member");
  const choice = Number(select.value);
  body.replaceChildren();
  select.replaceChildren();
  if (panel.hidden) return;
  select.add(new Option(inLanguage("Aile toplamı"), "0"));
  for (const member of members) select.add(new Option(member.name, String(member.id)));
  if (members.some((m) => m.id === choice)) select.value = String(choice);
  const data = annualIncomeRows(year, Number(select.value));
  byId("income-shared-note").hidden = !data.sharedPlan;
  const head = document.createElement("tr");
  for (const label of ["Kategori", String(year), ...data.months.map(monthWord), "Yıllık toplam"]) {
    const cell = makeElement("th", head.cells.length >= 2 ? "align-right" : "", label);
    cell.scope = "col";
    head.append(cell);
  }
  byId("income-comparison-head").replaceChildren(head);
  function line(name, label, values, summary) {
    const row = makeElement("tr", summary ? "group-row" : "");
    const cell = makeElement("th", "", name);
    cell.scope = "row";
    row.append(cell);
    addCell(row, label);
    for (const minor of [...values, values.reduce((a, b) => a + b, 0)]) addCell(row, formatMoney(minor / 100), "align-right");
    body.append(row);
  }
  function compare(name, plan, actual, summary = false) {
    if (plan) line(name, "Plan", plan, summary);
    line(name, "Gerçekleşen", actual, summary);
    if (plan) line(name, "Fark", actual.map((v, i) => v - plan[i]), summary);
  }
  compare("Bütçeye dahil", data.planned, data.total, true);
  if (data.sharedPlan) compare("Düzenli gelir toplamı", data.planned, data.regularTotal, true);
  for (const row of data.rows) compare(row.category.name, row.plan, row.actual);
  line("Bütçe dışı", "Gerçekleşen", data.outside, true);
  line("Tüm gelirler", "Gerçekleşen", data.total.map((v, i) => v + data.outside[i]), true);
}

// ---- Yıl seçimi ve özet ----
const currentYear = () => Number((settings.today || currentDateValue()).slice(0, 4));

// Yıl plana eklenmediyse kayıt engellenmez: önceki yılın oranları geçici olarak kullanılır ve haber verilir.
function missingYearNotice(year) {
  if (yearPlanned(year) || !sees("budget")) return null;
  const source = planYears().filter((y) => y < year).pop();
  const box = makeElement("div", "notice notice-action");
  box.appendChild(makeElement("span", "", `${year} yılı plana eklenmedi. ${source ? `${source} oranları geçici olarak kullanılıyor.` : "Kategorilerin başlangıç oranları geçici olarak kullanılıyor."}`));
  if (canManage()) box.appendChild(actionButton(`${year} yılını ekle`, `${year} yılını plana ekle`, () => openYearDialog(year), "btn btn-sm btn-primary"));
  return box;
}

// Kapatılmayan geçen yıl, ocaktan başlayarak hatırlatılır.
function openYearNotice() {
  const year = currentYear() - 1;
  if (!canManage() || !sees("budget") || yearClosed(year) || !transactions.some((t) => t.date.startsWith(`${year}-`))) return null;
  const box = makeElement("div", "notice notice-action");
  box.appendChild(makeElement("span", "", `${year} yılı kapatılmadı. Kapatırken harcanmayan para ${year} yatırımına aktarılır; ${year + 1} yılına tutar geçmez.`));
  box.appendChild(actionButton(`${year} yılını kapat`, `Yıllık Plan'da ${year} yılını aç`, () => {
    showPage("plan");
    planChoice = year;
    renderSummary();
    if (!yearPlanned(year)) { showToast(`${year} yılını kapatmak için önce “Yıl ekle” ile plana ekleyin.`); return; }
    byId("year-close-panel").scrollIntoView({ block: "start" });
  }, "btn btn-sm"));
  return box;
}

function renderPlanStats(year, income, totalMinor) {
  byId("plan-year").replaceChildren(...planYears().map((y) => new Option(String(y), String(y))));
  byId("plan-year").value = String(year);
  byId("plan-title").textContent = `${year} planı${yearClosed(year) ? " (kapatıldı)" : ""}`;
  byId("plan-notice").replaceChildren(...[missingYearNotice(currentYear())].filter(Boolean));
  const removable = canManage() && !yearClosed(year) && planYears().length > 1
    && (year > currentYear() || !transactions.some((t) => t.date.startsWith(String(year))));
  byId("plan-year-delete").hidden = !removable;
  byId("annual-income").textContent = formatMoney(income);
  byId("plan-source").textContent = income > 0 ? "üyelerin ay ay geçerli düzenli gelirleri" : "üye geliri tanımlı değil";
  const rateTotal = ratesTotal(year);
  byId("rate-total").textContent = `%${formatRate(rateTotal)}`;
  byId("rate-note").textContent = rateTotal < 100 ? `%${formatRate(100 - rateTotal)} dağıtılmamış` : "Gelirin tamamı dağıtıldı";
  byId("monthly-allocation").textContent = formatMoney(totalMinor / 1200);
}

// ---- Kategori tablosu ----
const planGroups = () => (settings.category_groups || []).filter((group) => group.active).map((group) => group.name);

function planGroupRow(name, items, targets, year) {
  const row = makeElement("tr", "group-row");
  const head = makeElement("th", "", name);
  head.scope = "rowgroup";
  row.appendChild(head);
  addCell(row, "");
  const rate = items.reduce((sum, category) => sum + rateFor(category, year), 0);
  const annual = items.reduce((sum, category) => sum + (targets.get(category.id) || 0), 0) / 100;
  const income = items.every((category) => category.behavior === "income");
  addCell(row, income ? "" : `%${formatRate(rate)}`, "align-right");
  addCell(row, income ? "" : formatMoney(annual), "align-right");
  addCell(row, income ? "" : formatMoney(annual / 12), "align-right");
  const actions = makeElement("td", "group-actions");
  if (canManage()) {
    const add = makeElement("button", "row-action group-add");
    add.type = "button";
    add.title = "Bu gruba kategori ekle";
    add.setAttribute("aria-label", `${name} grubuna kategori ekle`);
    add.appendChild(icon("plus"));
    add.addEventListener("click", () => openSettingsDialog("categories", null, { group: name, behavior: income ? "income" : "expense" }));
    actions.append(add);
  }
  row.appendChild(actions);
  return row;
}

function planRow(category, targets, year) {
  const row = document.createElement("tr");
  if (!category.active) row.classList.add("inactive-row");
  const income = category.behavior === "income";
  const nameCell = addCell(row, "");
  nameCell.appendChild(makeElement("span", "plan-category", category.name));
  if (!category.active) nameCell.appendChild(makeElement("span", "status-tag", "Pasif"));
  if (income && category.is_regular) nameCell.appendChild(makeElement("span", "kind-tag", "Düzenli"));
  addCell(row, income ? categoryTypeName(category) : category.behavior === "personal_goal" ? category.type : `${category.type}, ${category.is_family ? "aile" : "kişisel"}`, "type-label");
  if (income) {
    ["—", "—", "—"].forEach((text) => addCell(row, text, "align-right"));
  } else {
    const rate = rateFor(category, year);
    const annual = targets.get(category.id) / 100;
    const rateCell = addCell(row, `%${formatRate(rate)}`, "align-right");
    const before = rateFor(category, year - 1);
    if (planYears().includes(year - 1) && before !== rate) rateCell.appendChild(makeElement("small", "price-meta", `${year - 1}: %${formatRate(before)}`));
    addCell(row, formatMoney(annual), "align-right");
    const monthly = addCell(row, formatMoney(annual / 12), "align-right");
    const month = (settings.today || currentDateValue()).slice(0, 7);
    if (!category.is_family && members.some((member) => member.active && fixedLimit(member.id, month, category.id) !== undefined)) monthly.appendChild(makeElement("small", "price-meta", "sabit sınırı olan üye var"));
    else if (!category.is_family && activePeople() > 1 && annual) monthly.appendChild(makeElement("small", "price-meta", `kişi başına ${formatMoney(annual / 12 / activePeople())}`));
  }
  const actions = addCell(row, "");
  if (canManage()) actions.appendChild(actionButton("Düzenle", `${category.name} kategorisini düzenle`, () => openSettingsDialog("categories", category)));
  return row;
}

function renderPlan() {
  const year = planYear();
  const annualBase = expectedAnnualIncome(year);
  const { targets, total } = categoryAllocation(annualBase, year);
  renderPlanStats(year, annualBase, total);
  renderIncomeComparison(year);
  const spending = categories.reduce((sum, c) => sum + (isSpending(c) ? targets.get(c.id) : 0), 0);
  byId("plan-allocation").textContent = `Toplam tahsis ${formatMoney(total / 100)} · Harcanabilir bütçe ${formatMoney(spending / 100)} · Birikim ve yatırım ${formatMoney((total - spending) / 100)}`;
  const incomes = settings.categories.filter((category) => category.behavior === "income");
  const rows = planGroups().map((name) => [name, categories.filter((category) => category.group === name)]).filter(([, items]) => items.length);
  // Gelir türleri de aynı yerden yönetilir; oranları yoktur.
  [...new Set(incomes.map((category) => category.group_name))].forEach((name) => rows.push([name, incomes.filter((category) => category.group_name === name)]));
  byId("plan-categories").replaceChildren(...rows.flatMap(([name, items]) => [
    planGroupRow(name, items, targets, year), ...items.map((category) => planRow(category, targets, year))]));
}

// ---- Yıl ekleme ----
function openYearDialog(year) {
  const years = planYears();
  const suggested = year || (yearPlanned(currentYear()) ? Math.max(...years, currentYear()) + 1 : currentYear());
  byId("year-form").reset();
  byId("year-error").hidden = true;
  byId("year-new").value = String(suggested);
  byId("year-new-categories").replaceChildren();
  fillYearRates();
  openDialogBox("year-dialog");
}

function openDialogBox(id) {
  const dialog = byId(id);
  if (typeof dialog.showModal === "function") dialog.showModal();
  else dialog.setAttribute("open", "");
}

function rateInput(label, value) {
  const input = document.createElement("input");
  input.type = "text";
  input.inputMode = "decimal";
  input.autocomplete = "off";
  input.className = "rate-input";
  input.setAttribute("aria-label", label);
  input.value = value;
  return input;
}

// Oranlar bir önceki yılın planıyla dolu gelir.
function fillYearRates() {
  showProblem("year-error", "");
  const year = Number(byId("year-new").value) || currentYear();
  const body = byId("year-rates");
  body.replaceChildren();
  planGroups().forEach((name) => {
    const items = categories.filter((category) => category.active && category.group === name);
    if (!items.length) return;
    const head = makeElement("tr", "group-row");
    const title = makeElement("th", "", name);
    title.colSpan = 3;
    title.scope = "rowgroup";
    head.appendChild(title);
    body.appendChild(head);
    items.forEach((category) => {
      const row = document.createElement("tr");
      row.dataset.category = String(category.id);
      addCell(row, category.name);
      addCell(row, "", "align-right").appendChild(rateInput(`${category.name} oranı (%)`, formatRate(yearRate(category, year))));
      addCell(row, "", "align-right year-amount");
      body.appendChild(row);
    });
  });
  updateYearTotals();
}

function addYearCategory() {
  const row = makeElement("fieldset", "year-category");
  row.appendChild(makeElement("legend", "", "Yeni kategori"));
  const field = (label, element) => {
    const box = makeElement("label", "", label);
    box.appendChild(element);
    return box;
  };
  const input = (className, options = {}) => Object.assign(document.createElement("input"), { className, maxLength: 40, required: true, ...options });
  const group = makeElement("select", "year-category-group");
  group.required = true;
  settings.category_groups.filter((g) => g.active).forEach((g) => group.add(new Option(g.name, String(g.id))));
  const kind = document.createElement("select");
  kind.className = "year-category-kind";
  categoryTypes().filter((type) => type.active && type.behavior !== "income").forEach((type) => {
    if (type.is_family == null) {
      kind.add(new Option(type.name + " (aile)", type.id + ":family"));
      kind.add(new Option(type.name + " (kişisel)", type.id + ":personal"));
    } else kind.add(new Option(type.name, String(type.id)));
  });
  const first = makeElement("div", "form-row");
  first.append(field("Ad", input("year-category-name")), field("Grup", group));
  const second = makeElement("div", "form-row");
  second.append(field("Tür", kind), field("Oran (%)", rateInput("Yeni kategorinin oranı (%)", "")));
  const remove = makeElement("button", "btn btn-link btn-sm", "Bu kategoriyi çıkar");
  remove.type = "button";
  remove.addEventListener("click", () => { row.remove(); updateYearTotals(); });
  row.append(first, second, remove);
  kind.required = true;
  byId("year-new-categories").appendChild(row);
  row.querySelector("input").focus();
}

const readRate = (input) => (input.value.trim() ? parseRate(input.value) : 0);

function updateYearTotals() {
  const income = Math.round(expectedAnnualIncome(Number(byId("year-new").value) || currentYear()) * 100);
  const inputs = [...byId("year-form").querySelectorAll(".rate-input")];
  const rates = inputs.map((input) => {
    const rate = readRate(input);
    input.setCustomValidity(Number.isNaN(rate) ? "Oranı 0-100 arasında girin, örn. 12 ya da 2,5." : "");
    return Number.isNaN(rate) ? 0 : rate;
  });
  const total = rates.reduce((sum, rate) => sum + rate, 0);
  const { amounts, total: assigned } = shareOut(income, rates);
  inputs.forEach((input, i) => {
    const amount = input.closest("tr")?.querySelector(".year-amount");
    if (amount) amount.textContent = input.validity.valid ? formatMoney(amounts[i] / 100) : "";
  });
  const box = byId("year-total");
  const rest = 10000 - total;
  box.textContent = `Toplam %${formatRate(total / 100)}. ${rest === 0 ? "Gelirin tamamı dağıtıldı."
    : rest > 0 ? `Dağıtılmamış %${formatRate(rest / 100)}, yılda ${formatMoney((income - assigned) / 100)}.` : `%${formatRate(-rest / 100)} fazla; toplam %100'ü aşamaz.`}`;
  box.classList.toggle("over-text", rest < 0);
  byId("year-save").disabled = rest < 0;
}

async function submitYear(event) {
  event.preventDefault();
  const rates = {};
  byId("year-rates").querySelectorAll("tr[data-category]").forEach((row) => { rates[row.dataset.category] = readRate(row.querySelector(".rate-input")); });
  const added = [...byId("year-new-categories").children].map((row) => {
    const [typeId, owner] = row.querySelector(".year-category-kind").value.split(":");
    const type = categoryType(typeId);
    return { name: row.querySelector(".year-category-name").value.trim(), category_group_id: Number(row.querySelector(".year-category-group").value),
      category_type_id: type?.id, behavior: type?.behavior, is_family: owner ? owner === "family" : Boolean(type?.is_family), rate_bp: readRate(row.querySelector(".rate-input")) };
  });
  try {
    const { year } = await sendSettings("POST", "years", null, { year: Number(byId("year-new").value), rates, categories: added });
    byId("year-dialog").close();
    planChoice = year;
    await refreshAfterSettingsChange();
    showToast(`${year} yılı plana eklendi.`);
  } catch (error) {
    showProblem("year-error", error.message);
  }
}

async function deleteYear() {
  const year = planYear();
  if (!await confirmAction(`${year} yılı plandan silinsin mi? Yalnız bu yılın oranları silinir; kategoriler ve kayıtlar kalır.`)) return;
  try {
    await sendSettings("DELETE", "years", year);
    planChoice = null;
    await refreshAfterSettingsChange();
    showToast(`${year} yılı plandan silindi.`);
  } catch (error) {
    showToast(error.message);
  }
}

byId("plan-year").addEventListener("change", (event) => {
  planChoice = Number(event.target.value);
  renderPlan();
  loadYearClose();
});
byId("plan-year-add").addEventListener("click", () => openYearDialog());
byId("plan-year-delete").addEventListener("click", deleteYear);
byId("category-note").addEventListener("click", () => openSettingsDialog("categories"));
byId("year-new").addEventListener("change", fillYearRates);
byId("year-form").addEventListener("input", (event) => { if (event.target.classList.contains("rate-input")) updateYearTotals(); });
byId("year-form").addEventListener("submit", submitYear);
byId("year-add-category").addEventListener("click", addYearCategory);
["year-cancel", "year-close"].forEach((id) => byId(id).addEventListener("click", () => byId("year-dialog").close()));
