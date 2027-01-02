"""Üye, hesap, kategori, hedef ve senaryo kayıtları."""

from __future__ import annotations

import sqlite3
from datetime import date

import access
import clock
import interest
from access import ApiError
from balances import account_balance
from account_currency import currency
from currency_ledger import account_has_foreign_transfer, candidate_schema, effective_account_currency, is_foreign_account
from currency_projection import base_currency
from investments import portfolio
from fields import (ACCOUNT_KINDS, CATEGORY_BEHAVIORS, FIRST_MONTH, KASA_KINDS, MAX_AMOUNT_MINOR,
    MAX_DATE, MIN_DATE, SAVING_BEHAVIORS, clean_active, clean_date, clean_int, clean_month, clean_name, clean_new_name, next_month,
    optional_ref, require_object, turkish_fold)
from plan import effective_rates, plan_years

def validate_member(connection: sqlite3.Connection, payload: object, current: sqlite3.Row | None) -> dict[str, object]:
    payload = require_object(payload)
    values: dict[str, object] = {
        "name": clean_new_name(connection, "members", payload.get("name", current["name"] if current else None), "Ad", current),
        "monthly_income_minor": clean_int(payload.get("monthly_income_minor", current["monthly_income_minor"] if current else 0),
                                          "Aylık gelir", 0, MAX_AMOUNT_MINOR),
        "active": clean_active(payload, current["active"] if current else 1),
    }
    # Ayrılan üye bu ay daha sayılır; geliri de sonraki aydan kalkar.
    if values["active"]:
        values["inactive_from"] = None
    elif current is None or current["active"]:
        values["inactive_from"] = next_month(clock.today().strftime("%Y-%m"))
    # Aile kasasına aylık beklenen katkı isteğe bağlıdır; boş ya da 0 "serbest" demektir.
    expected = payload.get("kasa_expected_minor", current["kasa_expected_minor"] if current else None)
    if expected is not None:
        clean_int(expected, "Beklenen kasa katkısı", 0, MAX_AMOUNT_MINOR)
    values["kasa_expected_minor"] = expected or None
    previous = current["kasa_expected_minor"] if current else None
    values["kasa_expected_from"] = (current["kasa_expected_from"] if current else None) if values["kasa_expected_minor"] == previous \
        else clock.today().strftime("%Y-%m")
    role_id = payload.get("role_id", current["role_id"] if current else access.DEFAULT_ROLE_ID)
    if isinstance(role_id, bool) or not isinstance(role_id, int) or \
            connection.execute("SELECT 1 FROM roles WHERE id = ?", (role_id,)).fetchone() is None:
        raise ApiError(400, "Rol bulunamadı")
    values["role_id"] = role_id
    # Gelirin hangi aydan itibaren geçerli olduğu; yeni üyede varsayılan tüm geçmiş, düzenlemede bu ay.
    closed = connection.execute("SELECT MAX(year) FROM year_closings").fetchone()[0]
    if current is None:
        # Yıl kapatıldıysa yeni üyenin geliri kapalı ayları değiştirmesin.
        default_month = FIRST_MONTH if closed is None else f"{closed + 1}-01"
    else:
        default_month = clock.today().strftime("%Y-%m")
    values["_income_from"] = clean_month(payload.get("income_from") or default_month, "Gelirin geçerli olduğu ay")
    if payload.get("income_from") and "monthly_income_minor" in payload and values["_income_from"] != FIRST_MONTH:
        if closed is not None and values["_income_from"] <= f"{closed}-12":
            raise ApiError(409, f"{closed} yılı kapatıldı; gelir en erken Ocak {closed + 1} için girilebilir")
    limits = payload.get("limits")
    if limits is not None:
        for key, amount in require_object(limits).items():
            if not key.isdecimal() or connection.execute("SELECT 1 FROM categories WHERE id = ? AND is_family = 0 AND behavior <> 'income'",
                                                         (int(key[:18]),)).fetchone() is None:
                raise ApiError(400, "Sabit sınır yalnız kişisel bir kategoriye yazılır")
            if amount is not None:
                clean_int(amount, "Sabit sınır", 0, MAX_AMOUNT_MINOR)
    values["_limits"] = limits
    remove = payload.get("remove_income_from")
    values["_remove_income_from"] = clean_month(remove, "Silinecek gelir ayı") if remove is not None else None
    values["_incomes"] = clean_incomes(connection, payload.get("incomes"))
    values["_was_active"] = bool(current["active"]) if current is not None else True
    return values


def clean_incomes(connection: sqlite3.Connection, incomes: object) -> dict[int, list[int]]:
    """Aylara göre gelir: {yıl: 12 tutar}. Kapatılan yıl değiştirilmez."""
    if incomes is None:
        return {}
    closed = connection.execute("SELECT MAX(year) FROM year_closings").fetchone()[0]
    clean = {}
    for key, amounts in require_object(incomes).items():
        if not key.isdecimal() or len(key) != 4 or not MIN_DATE.year <= int(key) <= MAX_DATE.year or not isinstance(amounts, list) or len(amounts) != 12:
            raise ApiError(400, "Aylık gelirler her yıl için 12 tutar olmalıdır")
        if closed is not None and int(key) <= closed:
            raise ApiError(409, f"{closed} yılı kapatıldı; gelir en erken Ocak {closed + 1} için girilebilir")
        clean[int(key)] = [clean_int(amount, "Aylık gelir", 0, MAX_AMOUNT_MINOR) for amount in amounts]
    return dict(sorted(clean.items()))


def income_at(connection: sqlite3.Connection, member_id: int, month: str) -> int:
    row = connection.execute("SELECT monthly_income_minor FROM member_incomes WHERE member_id = ? AND effective_month <= ?"
                             " ORDER BY effective_month DESC LIMIT 1", (member_id, month)).fetchone()
    return row[0] if row else 0


def closed_incomes(connection: sqlite3.Connection, member_id: int) -> list[int] | None:
    """Üyenin kapatılmış yılların her ayındaki beklenen geliri; gelir geçmişi hiç yoksa (eski kayıt) None."""
    if connection.execute("SELECT 1 FROM member_incomes WHERE member_id = ?", (member_id,)).fetchone() is None:
        return None
    years = [row[0] for row in connection.execute("SELECT year FROM year_closings ORDER BY year")]
    return [income_at(connection, member_id, f"{year}-{month:02d}") for year in years for month in range(1, 13)]


def shaped_past(connection: sqlite3.Connection, member_id: int) -> bool:
    """Hiç kaydı olmayan üye de geçmişi belirlemiş olabilir: geliri biten ayların bütçesine, kendisi kapalı yılın kişi
    başına payına girmiştir. Böyle üye silinmez, pasifleştirilir."""
    joined, first = connection.execute("SELECT substr(created_at, 1, 7), (SELECT MIN(substr(created_at, 1, 7)) FROM members)"
                                       " FROM members WHERE id = ?", (member_id,)).fetchone()
    closed = connection.execute("SELECT MAX(year) FROM year_closings").fetchone()[0]
    if closed is not None and (joined <= max(f"{closed}-12", first) or any(closed_incomes(connection, member_id) or [])):
        return True
    earning = connection.execute("SELECT 1 FROM member_incomes WHERE member_id = ? AND monthly_income_minor > 0", (member_id,)).fetchone()
    return earning is not None and joined < clock.today().strftime("%Y-%m")


def keep_closed_incomes(connection: sqlite3.Connection, member_id: int, before: list[int] | None) -> None:
    """Gelir geçmişini hangi yoldan değiştirirse değiştirsin, kapatılan yılın ayları aynı kalır."""
    after = closed_incomes(connection, member_id)
    if before is not None and after != (before or [0] * len(after or [])):
        closed = connection.execute("SELECT MAX(year) FROM year_closings").fetchone()[0]
        raise ApiError(409, f"{closed} yılı kapatıldı; gelir en erken Ocak {closed + 1} için girilebilir")


def save_year_incomes(connection: sqlite3.Connection, member_id: int, year: int, amounts: list[int]) -> None:
    """Yılın 12 ayını yazar. Aralık tutarı sonraki yılda da sürer; geçmiş yıl düzeltilirken sonraki yılın geliri değişmez."""
    after = f"{year + 1}-01"
    if year < clock.today().year:
        connection.execute("INSERT OR IGNORE INTO member_incomes (member_id, effective_month, monthly_income_minor) VALUES (?, ?, ?)",
                           (member_id, after, income_at(connection, member_id, after)))
    for number, amount in enumerate(amounts, 1):
        month = f"{year}-{number:02d}"
        if month != FIRST_MONTH:
            connection.execute("DELETE FROM member_incomes WHERE member_id = ? AND effective_month = ?", (member_id, month))
        # Ocak her zaman yazılır: önceki yılın Aralık'ı sonradan değişirse bu yıl girilen tutarlar kaymaz.
        if number == 1 or income_at(connection, member_id, month) != amount:
            connection.execute("INSERT OR REPLACE INTO member_incomes (member_id, effective_month, monthly_income_minor) VALUES (?, ?, ?)", (member_id, month, amount))


def save_kasa_expectation(connection: sqlite3.Connection, member_id: int, amount: int | None) -> None:
    """Beklenen kasa katkısını bu aydan geçerli yazar; geçmiş aylar o günkü tutarla karşılaştırılmaya devam eder."""
    month = clock.today().strftime("%Y-%m")
    last = connection.execute("SELECT amount_minor FROM kasa_expectations WHERE member_id = ? AND effective_month <= ? ORDER BY effective_month DESC LIMIT 1",
                              (member_id, month)).fetchone()
    if (amount or 0) != (last[0] if last else 0):
        connection.execute("INSERT INTO kasa_expectations (member_id, effective_month, amount_minor) VALUES (?, ?, ?)"
                           " ON CONFLICT (member_id, effective_month) DO UPDATE SET amount_minor = excluded.amount_minor", (member_id, month, amount or 0))


def save_member_limits(connection: sqlite3.Connection, member_id: int, limits: dict[str, int | None]) -> None:
    """Sabit sınırları bu aydan geçerli yazar; geçmiş ayların sınırı değişmez. None: yeniden eşit pay."""
    month = clock.today().strftime("%Y-%m")
    closed = connection.execute("SELECT MAX(year) FROM year_closings").fetchone()[0]
    if closed is not None:  # 31 Aralık'ta kapatılan yılın son ayı değişmez
        month = max(month, f"{closed + 1}-01")
    for key, amount in limits.items():
        connection.execute("DELETE FROM member_limits WHERE member_id = ? AND category_id = ? AND effective_month >= ?", (member_id, int(key), month))
        last = connection.execute("SELECT amount_minor FROM member_limits WHERE member_id = ? AND category_id = ? ORDER BY effective_month DESC LIMIT 1",
                                  (member_id, int(key))).fetchone()
        if amount != (last[0] if last else None):
            connection.execute("INSERT INTO member_limits (member_id, category_id, effective_month, amount_minor) VALUES (?, ?, ?, ?)",
                               (member_id, int(key), month, amount))


def validate_role(connection: sqlite3.Connection, payload: object, current: sqlite3.Row | None) -> dict[str, object]:
    payload = require_object(payload)
    values: dict[str, object] = {"name": clean_new_name(connection, "roles", payload.get("name", current["name"] if current else None), "Rol adı", current)}
    for key in access.ROLE_PERMISSIONS:
        value = payload.get(key, bool(current[key]) if current else False)
        if not isinstance(value, bool):
            raise ApiError(400, f"{key} alanı true/false olmalıdır")
        values[key] = int(value)
    if values["manage_settings"] and not all(values[key] for key in access.ROLE_PERMISSIONS):
        raise ApiError(400, "Aile ayarlarını değiştiren rol aile bilgilerinin hepsini görmelidir")
    return values


def validate_goal(connection: sqlite3.Connection, payload: object, current: sqlite3.Row | None) -> dict[str, object]:
    payload = require_object(payload)
    member = payload.get("member_id", current["member_id"] if current else None)
    if member is not None:
        clean_int(member, "Üye", 1, 2**62)
        if connection.execute("SELECT 1 FROM members WHERE id = ?", (member,)).fetchone() is None:
            raise ApiError(400, "Hedefin üyesi bulunamadı")
    account = payload.get("account_id", current["account_id"] if current else None)
    active = clean_active(payload, current["active"] if current else 1)
    if account is not None:
        clean_int(account, "Hesap", 1, 2**62)
        row = connection.execute("SELECT * FROM accounts WHERE id = ?", (account,)).fetchone()
        if is_foreign_account(connection,row) or (row is not None and account_has_foreign_transfer(connection,account)):
            raise ApiError(409,"Döviz hesabı veya döviz transferi geçmişi olan hesap hedefe bağlanamaz.")
        if row is None or row["kind"] == "kredi_karti" or not row["track_balance"]:
            raise ApiError(400, "Hedefe yalnız bakiyesi izlenen, kredi kartı olmayan bir hesap bağlanabilir")
        # Bir hedef hesap bakiyesinin tamamını okur: kişisel ve ortak parayı karıştırma.
        # Eski bağlantıları değiştirmeden düzenlemeye izin ver; yeni uyumsuz bağlantı oluşturma.
        if row["owner_member_id"] != member and (current is None or current["account_id"] != account or current["member_id"] != member):
            raise ApiError(400, "Hedef ile bağlı hesabın sahibi aynı olmalıdır")
        # Bir hesabın parası iki hedefte birden sayılmaz.
        other = connection.execute("SELECT id FROM goals WHERE account_id = ? AND active = 1 AND id IS NOT ?",
                                   (account, current["id"] if current else None)).fetchone()
        if active and other is not None:
            # Öteki hedef başkasının özel hedefi olabilir; adı söylenmez.
            raise ApiError(400, "Bu hesap başka bir hedefe bağlı")
    target_date = payload.get("target_date", current["target_date"] if current else None)
    # "Tamamlandı": hedef listeden kalkar ve bağlı hesabı serbest kalır; yeniden etkinleştirilince işaret silinir.
    completed = payload.get("completed", False)
    if not isinstance(completed, bool):
        raise ApiError(400, "completed true ya da false olmalıdır")
    if completed:
        active = 0
    finished = current["completed_date"] if current else None
    return {
        "name": clean_name(payload.get("name", current["name"] if current else None), "Ad"),
        "member_id": member,
        "target_minor": clean_int(payload.get("target_minor", current["target_minor"] if current else None),
                                  "Hedef tutar", 1, MAX_AMOUNT_MINOR),
        "target_date": None if target_date in (None, "") else clean_date(target_date, "Hedef tarihi"),
        "account_id": account,
        "active": active,
        "completed_date": None if active else finished or (clock.today().isoformat() if completed else None),
    }


def validate_goal_entry(connection: sqlite3.Connection, payload: object, current: sqlite3.Row | None) -> dict[str, object]:
    payload = require_object(payload)
    goal_id = clean_int(payload.get("goal_id", current["goal_id"] if current else None), "Hedef", 1, 2**62)
    goal = connection.execute("SELECT account_id FROM goals WHERE id = ?", (goal_id,)).fetchone()
    if goal is None:
        raise ApiError(400, "Hedef bulunamadı")
    if goal["account_id"] is not None:
        raise ApiError(400, "Hesaba bağlı hedefte birikim hesabın bakiyesinden okunur")
    amount = clean_int(payload.get("amount_minor", current["amount_minor"] if current else None), "Tutar",
                       -MAX_AMOUNT_MINOR, MAX_AMOUNT_MINOR)
    if not amount:
        raise ApiError(400, "Tutar sıfır olamaz")
    # Bir katkı başka hedefe taşınırken kaynak hedef eksiye düşmemeli.
    # Bu denetim, hedef kaydı silmedeki bakiye kuralıyla aynıdır.
    if current is not None and current["goal_id"] != goal_id:
        source_left = connection.execute(
            "SELECT COALESCE(SUM(amount_minor), 0) FROM goal_entries WHERE goal_id = ? AND id != ?",
            (current["goal_id"], current["id"])).fetchone()[0]
        if source_left < 0:
            raise ApiError(409, "Bu kayıt taşınırsa kaynak hedefteki birikim eksiye düşer; önce ilgili çekimi düzeltin")
    others = connection.execute("SELECT COALESCE(SUM(amount_minor), 0) FROM goal_entries WHERE goal_id = ? AND id IS NOT ?",
                                (goal_id, current["id"] if current else None)).fetchone()[0]
    if others + amount < 0:
        raise ApiError(400, "Hedefte bu kadar birikim yok")
    note = payload.get("note", current["note"] if current else "")
    if not isinstance(note, str) or len(note.strip()) > 80:
        raise ApiError(400, "Not en çok 80 karakter olabilir")
    return {
        "goal_id": goal_id,
        "entry_date": clean_date(payload.get("entry_date", current["entry_date"] if current else None), "Tarih", future_ok=False),
        "amount_minor": amount,
        "note": note.strip(),
    }


def summarize_goals(connection: sqlite3.Connection, settings: dict, today: date) -> None:
    """Yüklenmiş bakiyeleri ve hedef kayıtlarını kullan. Gerekiyorsa portföyü istek başına bir kez hesapla."""
    goals = settings["goals"]
    if not goals:
        return
    entries: dict[int, int] = {}
    for entry in settings["goal_entries"]:
        key = entry["goal_id"]
        entries[key] = entries.get(key, 0) + entry["amount_minor"]

    linked = {goal["account_id"] for goal in goals}
    accounts = {a["id"]: a for a in settings["accounts"] if a["id"] in linked and a["kind"] != "kredi_karti"
                and a["balance_minor"] is not None}
    balances = {key: account["balance_minor"] for key, account in accounts.items()}
    invested = dict.fromkeys(accounts, 0)
    # Ortak hesaba bağlı kişisel yatırımı aile hedefine ekleme.
    assets = {a["id"] for a in settings["assets"] if a["account_id"] in accounts
              and a["owner_member_id"] == accounts[a["account_id"]]["owner_member_id"]}
    if assets:
        for row in portfolio(connection, today.isoformat())["assets"]:
            if row["asset_id"] in assets:
                invested[row["account_id"]] += row["cost_minor"] if row["value_minor"] is None else row["value_minor"]
    for goal in goals:
        account_id = goal["account_id"]
        cash = balances.get(account_id)
        investment = invested.get(account_id)
        saved = entries.get(goal["id"], 0) if account_id is None else None if cash is None else cash + investment
        goal.update(goal_summary(goal, today, saved))
        goal.update(linked_balance_minor=cash, linked_assets_minor=investment)


def goal_summary(goal: dict, today: date, saved: int | None) -> dict[str, object]:
    """Hedefte biriken, kalan ve hedef tarihine yetişmek için ayda ayrılması gereken tutar."""
    remaining = None if saved is None else max(0, goal["target_minor"] - saved)
    months_left = monthly = None
    overdue = False
    if goal["target_date"] and remaining:
        target = date.fromisoformat(goal["target_date"])
        overdue = target < today
        if not overdue:
            # Bu ay içindeki hedef için kalanın tamamı gerekir.
            months_left = max(1, (target.year - today.year) * 12 + target.month - today.month)
            monthly = -(-remaining // months_left)
    return {"saved_minor": saved, "remaining_minor": remaining, "months_left": months_left,
            "monthly_needed_minor": monthly, "overdue": overdue}


def sync_member_income(connection: sqlite3.Connection, member_id: int, amount: int, month: str, changed: bool,
                       remove_month: str | None = None, was_active: bool = True, active: bool = True, new: bool = False,
                       incomes: dict[int, list[int]] | None = None) -> None:
    """Gelir geçmişini günceller ve üyenin bugünkü gelirini geçmişten yeniden hesaplar.
    Pasifleştirilen üyenin geliri sonraki aydan 0 olur; böylece geçmiş ayların beklenen geliri korunur."""
    this_month = clock.today().strftime("%Y-%m")
    if not connection.execute("SELECT 1 FROM member_incomes WHERE member_id = ?", (member_id,)).fetchone():
        # Geçmişi olmayan üye (eski kayıt ya da eksik geri yükleme): mevcut gelir başlangıç kabul edilir.
        current = connection.execute("SELECT monthly_income_minor FROM members WHERE id = ?", (member_id,)).fetchone()[0]
        connection.execute("INSERT INTO member_incomes (member_id, effective_month, monthly_income_minor) VALUES (?, ?, ?)",
                           (member_id, FIRST_MONTH, 0 if new and month > FIRST_MONTH else amount if changed else current))
    upsert = ("INSERT INTO member_incomes (member_id, effective_month, monthly_income_minor) VALUES (?, ?, ?)"
              " ON CONFLICT (member_id, effective_month) DO UPDATE SET monthly_income_minor = excluded.monthly_income_minor")
    if remove_month is not None:
        if remove_month == FIRST_MONTH:
            raise ApiError(400, "Başlangıç geliri silinemez; tutarını değiştirebilirsiniz")
        if connection.execute("DELETE FROM member_incomes WHERE member_id = ? AND effective_month = ?", (member_id, remove_month)).rowcount == 0:
            raise ApiError(404, "Bu ay için gelir kaydı yok")
    if changed:
        connection.execute(upsert, (member_id, month, amount))
    if incomes and not active:
        raise ApiError(400, "Pasif üyeye aylık gelir yazılamaz")
    for year, amounts in (incomes or {}).items():
        save_year_incomes(connection, member_id, year, amounts)
    if was_active and not active:
        connection.execute(upsert, (member_id, next_month(this_month), 0))
        # İleri tarihli zam, ayrılan üyenin gelirini geri getirmesin.
        connection.execute("DELETE FROM member_incomes WHERE member_id = ? AND effective_month > ?", (member_id, next_month(this_month)))
    elif active and not was_active:
        last = connection.execute(
            "SELECT monthly_income_minor FROM member_incomes WHERE member_id = ? AND monthly_income_minor > 0 AND effective_month <= ?"
            " ORDER BY effective_month DESC LIMIT 1", (member_id, this_month)).fetchone()
        if not changed and last:
            connection.execute(upsert, (member_id, this_month, last[0]))
        connection.execute("DELETE FROM member_incomes WHERE member_id = ? AND effective_month > ? AND monthly_income_minor = 0",
                           (member_id, this_month))
    now = connection.execute(
        "SELECT monthly_income_minor FROM member_incomes WHERE member_id = ? AND effective_month <= ? ORDER BY effective_month DESC LIMIT 1",
        (member_id, this_month),
    ).fetchone()
    connection.execute("UPDATE members SET monthly_income_minor = ? WHERE id = ?", (now[0] if now else 0, member_id))


def validate_account(connection: sqlite3.Connection, payload: object, current: sqlite3.Row | None) -> dict[str, object]:
    payload = require_object(payload)
    kind = payload.get("kind", current["kind"] if current else "banka")
    if kind not in ACCOUNT_KINDS:
        raise ApiError(400, "Hesap türü geçersiz")
    owner = payload.get("owner_member_id", current["owner_member_id"] if current else None)
    if owner is not None:
        clean_int(owner, "Sahip", 1, 2**62)
        if connection.execute("SELECT 1 FROM members WHERE id = ?", (owner,)).fetchone() is None:
            raise ApiError(400, "Sahip üye bulunamadı")
    if current and current["kind"] == "kredi_karti" and (kind != current["kind"] or
            not payload.get("track_balance", current["track_balance"]) or
            payload.get("opening_date", current["opening_date"]) != current["opening_date"]):
        if connection.execute("SELECT 1 FROM transactions WHERE card_unit IS NOT NULL AND (account_id=? OR target_account_id=?)",
                              (current["id"], current["id"])).fetchone():
            raise ApiError(409, "Döviz ekstresi bulunan kartın türü ve izleme başlangıcı değiştirilemez")
    if current is not None and owner != current["owner_member_id"]:
        # Bir hesabın sahibini değiştirerek doğrulanmış hedef/varlık bağlantılarını bozma.
        if connection.execute("SELECT 1 FROM goals WHERE account_id = ? AND member_id IS NOT ?", (current["id"], owner)).fetchone():
            raise ApiError(409, "Bu hesaba bağlı hedefin sahibi farklı; önce hedef bağlantısını düzenleyin")
        if owner is not None and connection.execute(
                "SELECT 1 FROM assets WHERE account_id = ? AND owner_member_id IS NOT ?", (current["id"], owner)).fetchone():
            raise ApiError(409, "Bu hesaba bağlı varlığın sahibi farklı; önce varlığın sahibini düzenleyin")
    day = payload.get("payment_day", current["payment_day"] if current else None)
    if day is not None:
        clean_int(day, "Ödeme günü", 1, 31)
    statement_day = payload.get("statement_day", current["statement_day"] if current else None)
    if statement_day is not None:
        clean_int(statement_day, "Hesap kesim günü", 1, 31)
    limit = payload.get("credit_limit_minor", current["credit_limit_minor"] if current else None)
    if limit is not None:
        clean_int(limit, "Kart limiti", 0, MAX_AMOUNT_MINOR)
    if kind != "kredi_karti":
        day = statement_day = limit = None
    elif current is not None and current["kind"] != kind and connection.execute(
            "SELECT (SELECT COUNT(*) FROM assets WHERE account_id = :id) + (SELECT COUNT(*) FROM goals WHERE account_id = :id)",
            {"id": current["id"]}).fetchone()[0]:
        raise ApiError(409, "Bu hesaba yatırım varlığı ya da hedef bağlı; kredi kartına çevrilemez")
    saving = payload.get("saving_category_id", current["saving_category_id"] if current else None)
    if saving is not None:
        clean_int(saving, "Birikim kutusu", 1, 2**62)
        box = connection.execute("SELECT * FROM categories WHERE id = ?", (saving,)).fetchone()
        if not box or box["behavior"] not in SAVING_BEHAVIORS or kind == "kredi_karti":
            raise ApiError(400, "Birikim veya yatırım kategorisi ve kart olmayan bir hesap seçin")
        if bool(box["is_family"]) != (owner is None):
            raise ApiError(400, "Kişisel birikim için üye hesabı, aile birikimi için ortak hesap seçin")
        if not box["active"] and (not current or saving != current["saving_category_id"]):
            raise ApiError(400, "Birikim kategorisi pasif")
    if current and (saving != current["saving_category_id"] or (saving and owner != current["owner_member_id"])):
        if connection.execute("SELECT 1 FROM transactions WHERE transaction_type = 'transfer'"
                              " AND (account_id = :id OR target_account_id = :id)", {"id": current["id"]}).fetchone():
            raise ApiError(409, "Geçmiş aktarımları korumak için yeni bir birikim hesabı açın")
    # Yeni ortak hesap kendiliğinden aile kasası sayılır.
    kasa = payload.get("is_kasa", bool(current["is_kasa"]) if current else kind == "ortak")
    if saving and kasa and owner is not None:
        raise ApiError(400, "Kişisel birikim hesabı aile kasası olamaz")
    if not isinstance(kasa, bool):
        raise ApiError(400, "is_kasa alanı true/false olmalıdır")
    track = payload.get("track_balance", bool(current["track_balance"]) if current else False)
    if not isinstance(track, bool):
        raise ApiError(400, "track_balance alanı true/false olmalıdır")
    opening = payload.get("opening_balance_minor", current["opening_balance_minor"] if current else 0)
    opening_date = payload.get("opening_date", current["opening_date"] if current else None)
    real = payload.get("real_balance_minor")
    currency_fields = {}
    if candidate_schema(connection):
        base=base_currency(connection)
        previous=effective_account_currency(connection,current) if current is not None else base
        unit=currency(payload.get("currency",previous))
        if current is not None and unit != previous:
            raise ApiError(409,"Hesabın para birimi değiştirilemez.")
        if current is not None and account_has_foreign_transfer(connection,current["id"]):
            if (owner != current["owner_member_id"] or kind != current["kind"] or not track or kasa
                    or saving is not None or opening != current["opening_balance_minor"]
                    or opening_date != current["opening_date"]):
                raise ApiError(409,"Döviz transferi geçmişi varken hesap yapısı değiştirilemez.")
            # Bugünkü tutarla düzeltme aile para birimindeki hesapta açıktır: yalnız açılış bakiyesi kayar, işlemler ve kurlar değişmez.
        if unit != base:
            if kind not in ("banka","nakit") or not track or owner is None or kasa or saving is not None:
                raise ApiError(409,"Döviz hesabı bakiyesi izlenen kişisel banka/nakit hesabı olmalıdır.")
            if payload.get("interest_rule") not in (None,""):
                raise ApiError(409,"Döviz hesabında faiz kuralı desteklenmiyor.")
            if opening or real is not None:
                raise ApiError(409,"Döviz bakiyesi düzeltilemez; para girişini açık işlemle kaydedin.")
            if current is not None and (owner != current["owner_member_id"] or kind != current["kind"]
                                        or opening_date != current["opening_date"]):
                raise ApiError(409,"Döviz hesabının sahibi, türü ve açılış tarihi değiştirilemez.")
        currency_fields = {"currency":unit}
    elif "currency" in payload:
        raise ApiError(409,"Hesap para birimi bu sürümde kullanılamaz.")
    if real is not None:
        # Fark sunucudaki bakiyeye göre bulunur: form açıkken başkasının girdiği işlem düzeltmeyi kaydırmaz.
        clean_int(real, "Bugünkü tutar", -MAX_AMOUNT_MINOR, MAX_AMOUNT_MINOR)
        if current is None or not current["track_balance"]:
            raise ApiError(400, "Bugünkü tutar yalnız bakiyesi izlenen hesapta yazılır")
        today = clock.today().isoformat()
        if current["opening_date"] and current["opening_date"] > today:
            raise ApiError(400, "Açılış tarihinden önce bugünkü bakiye düzeltilemez")
        opening = current["opening_balance_minor"] + real - account_balance(connection, dict(current), today)
        opening_date = current["opening_date"]
    clean_int(opening, "Açılış bakiyesi", -MAX_AMOUNT_MINOR, MAX_AMOUNT_MINOR)
    if opening_date in (None, ""):
        opening_date = clock.today().isoformat() if track else None
    else:
        try:
            parsed = date.fromisoformat(opening_date) if isinstance(opening_date, str) else None
        except ValueError:
            parsed = None
        if parsed is None or parsed.isoformat() != opening_date or not MIN_DATE <= parsed <= MAX_DATE:
            raise ApiError(400, "Açılış tarihi YYYY-MM-DD biçiminde, 2000-2100 aralığında olmalıdır")
    rule = (interest.validate_rule(payload["interest"], kind, track, opening_date)
            if "interest" in payload else interest.decode_rule(current["interest_rule"], kind, track, opening_date) if current else None)
    if rule is not None and currency_fields.get("currency") not in (None,base_currency(connection)):
        raise ApiError(409,"Döviz hesabında faiz kuralı desteklenmiyor.")
    if rule is not None and (owner is None or kasa and kind in KASA_KINDS):
        raise ApiError(400, "Faiz kaydı yalnız aktif, izlenen, kişisel hesapta yapılabilir")
    return {
        "interest_rule": interest.encode_rule(rule),
        **currency_fields,
        "name": clean_new_name(connection, "accounts", payload.get("name", current["name"] if current else None), "Ad", current, owner),
        "kind": kind,
        "owner_member_id": owner,
        "saving_category_id": saving,
        "payment_day": day,
        "statement_day": statement_day,
        "credit_limit_minor": limit,
        "is_kasa": int(kasa and kind in KASA_KINDS),
        "track_balance": int(track),
        "opening_balance_minor": opening,
        "opening_date": opening_date,
        "active": clean_active(payload, current["active"] if current else 1),
    }


def keep_closed_kind(connection: sqlite3.Connection, current: sqlite3.Row, behavior: str, regular: object) -> None:
    """Kapatılan yılda payı ya da kaydı olan kategorinin türü o yılın raporunu ve bütçesini belirler; sonradan değişmez."""
    if behavior == current["behavior"]:
        if behavior != "income" or bool(regular) == bool(current["is_regular"]):
            return
    elif {behavior, current["behavior"]} == {"expense", "donation"}:
        return  # ikisi de harcama bütçesidir; hiçbir toplam değişmez
    closed = connection.execute(
        "SELECT MAX(year) FROM year_closings y WHERE EXISTS (SELECT 1 FROM plan_rates WHERE year = y.year AND category_id = :id AND rate_bp > 0)"
        " OR EXISTS (SELECT 1 FROM transactions WHERE category_id = :id AND transaction_date BETWEEN y.year || '-01-01' AND y.year || '-12-31')",
        {"id": current["id"]}).fetchone()[0]
    if closed is not None:
        raise ApiError(409, f"Bu kategori kapatılan {closed} yılında kullanıldı; türü değiştirilemez. Yeni bir kategori ekleyip bunu pasifleştirin")


def validate_category_group(connection: sqlite3.Connection, payload: object, current: sqlite3.Row | None) -> dict[str, object]:
    payload = require_object(payload)
    active = clean_active(payload, current["active"] if current else 1)
    if current and not active and connection.execute(
            "SELECT 1 FROM categories WHERE category_group_id = ?", (current["id"],)).fetchone():
        raise ApiError(409, "Önce bu gruptaki kategorileri taşıyın")
    order = payload.get("sort_order", current["sort_order"] if current else None)
    if order is None:
        order = min(1_000_000, connection.execute("SELECT COALESCE(MAX(sort_order), 0) + 10 FROM category_groups").fetchone()[0])
    return {
        "name": clean_new_name(connection, "category_groups", payload.get("name", current["name"] if current else None), "Grup", current),
        "active": active,
        "sort_order": clean_int(order, "Sıra", 0, 1_000_000),
    }


def resolve_group(connection: sqlite3.Connection, payload: dict, current: sqlite3.Row | None) -> dict[str, object]:
    if "category_group_id" in payload:
        key = clean_int(payload["category_group_id"], "Grup", 1, 2**52 - 1)
        group = connection.execute("SELECT * FROM category_groups WHERE id = ?", (key,)).fetchone()
        if not group or payload.get("group_name", group["name"]) != group["name"]:
            raise ApiError(400, "Kategori grubu bulunamadı veya adı değişti")
    else:
        # Older clients sent a free-form name. Only admins may create a missing group.
        name = clean_name(payload.get("group_name", current["group_name"] if current else None), "Grup")
        group = connection.execute("SELECT * FROM category_groups WHERE name = ?", (name,)).fetchone()
        if not group:
            if "category_type_id" in payload:
                raise ApiError(400, "Önce Ayarlar’dan bir kategori grubu oluşturun")
            values = validate_category_group(connection, {"name": name}, None)
            key = connection.execute("INSERT INTO category_groups(name,sort_order) VALUES (:name,:sort_order)", values).lastrowid
            return {"category_group_id": key, "group_name": name, "_new_group": True}
    if not group["active"]:
        raise ApiError(400, "Kategori grubu pasif")
    return {"category_group_id": group["id"], "group_name": group["name"]}


def validate_category_type(connection: sqlite3.Connection, payload: object, current: sqlite3.Row | None) -> dict[str, object]:
    """A household label is editable; the financial behavior of an in-use type is not."""
    payload = require_object(payload)
    behavior = payload.get("behavior", current["behavior"] if current else None)
    if not isinstance(behavior, str) or behavior not in CATEGORY_BEHAVIORS:
        raise ApiError(400, "Kategori türünün hesaplama davranışı geçersiz")
    family = payload.get("is_family", current["is_family"] if current else behavior in SAVING_BEHAVIORS)
    if "is_family" in payload and not isinstance(family, bool):
        raise ApiError(400, "Tür sahipliği true/false olmalıdır")
    active = clean_active(payload, current["active"] if current else 1)
    if current and (behavior != current["behavior"] or family != current["is_family"] or not active) and connection.execute(
            "SELECT 1 FROM categories WHERE category_type_id = ?", (current["id"],)).fetchone():
        raise ApiError(409, "Kullanılan türün davranışı veya sahipliği değiştirilemez ve tür pasifleştirilemez")
    if behavior in ("income", "personal_goal") and family:
        raise ApiError(400, "Gelir ve kişisel hedef üye bazında izlenir")
    if family is None and behavior not in ("expense", "donation"):
        family = behavior in SAVING_BEHAVIORS
    order = payload.get("sort_order", current["sort_order"] if current else None)
    if order is None:
        order = min(1_000_000, connection.execute("SELECT COALESCE(MAX(sort_order), 0) + 10 FROM category_types").fetchone()[0])
    return {
        "name": clean_new_name(connection, "category_types", payload.get("name", current["name"] if current else None), "Tür adı", current),
        "behavior": behavior,
        "is_family": family,
        "active": active,
        "sort_order": clean_int(order, "Sıra", 0, 1_000_000),
    }


def resolve_category_type(connection: sqlite3.Connection, payload: dict, current: sqlite3.Row | None) -> tuple[int, str]:
    """New clients choose a definition. Legacy behavior-only clients retain compatible types."""
    if "category_type_id" in payload:
        type_id = clean_int(payload["category_type_id"], "Kategori türü", 1, 2**52 - 1)
        row = connection.execute("SELECT * FROM category_types WHERE id = ?", (type_id,)).fetchone()
        if row is None or (not row["active"] and (current is None or current["category_type_id"] != type_id)):
            raise ApiError(400, "Kategori türü bulunamadı ya da pasif")
        if "behavior" in payload and payload["behavior"] != row["behavior"]:
            raise ApiError(400, "Tür ve hesaplama davranışı uyuşmuyor")
        return row["id"], row["behavior"]
    behavior = payload.get("behavior", current["behavior"] if current else "expense")
    if not isinstance(behavior, str) or behavior not in CATEGORY_BEHAVIORS:
        raise ApiError(400, "Kategori davranışı geçersiz")
    if current is not None and current["behavior"] == behavior and current["category_type_id"] is not None:
        return current["category_type_id"], behavior
    family = behavior in SAVING_BEHAVIORS or (behavior in ("expense", "donation") and
                                            bool(payload.get("is_family", current["is_family"] if current else False)))
    row = connection.execute("SELECT id FROM category_types WHERE behavior = ? AND active = 1"
                             " AND (is_family IS NULL OR is_family = ?) ORDER BY is_family IS NOT NULL, sort_order, id LIMIT 1",
                             (behavior, family)).fetchone()
    if row is None:
        raise ApiError(400, "Bu davranış için önce Ayarlar'dan etkin bir kategori türü tanımlayın")
    return row["id"], behavior


def validate_category(connection: sqlite3.Connection, payload: object, current: sqlite3.Row | None) -> dict[str, object]:
    payload = require_object(payload)
    name = clean_new_name(connection, "categories", payload.get("name", current["name"] if current else None), "Ad", current)
    if turkish_fold(name) == "transfer":
        raise ApiError(400, "\"Transfer\" adı ayrılmıştır")
    type_id, behavior = resolve_category_type(connection, payload, current)
    if current is not None:
        keep_closed_kind(connection, current, behavior, payload.get("is_regular", bool(current["is_regular"])))
    rate = clean_int(payload.get("rate_bp", current["rate_bp"] if current else 0), "Oran", 0, 10000)
    active = clean_active(payload, current["active"] if current else 1)
    # "year" gelirse oran o yılın planına yazılır; genel oran (önceki yıllar) ve eklenmiş sonraki yıllar değişmez.
    year = payload.get("year")
    year_rate = None
    if year is not None:
        clean_int(year, "Yıl", MIN_DATE.year, MAX_DATE.year)
        if year not in plan_years(connection):
            raise ApiError(400, f"Önce Yıllık Plan'da {year} yılını ekleyin")
    if behavior == "income":
        rate = 0
        if current is not None:
            if connection.execute("SELECT 1 FROM year_rates WHERE category_id = ? AND rate_bp > 0",
                                  (current["id"],)).fetchone():
                raise ApiError(409, "Yıllık plan payı olan kategori gelire çevrilemez. Yeni bir gelir kategorisi ekleyin")
            connection.execute("DELETE FROM year_rates WHERE category_id = ?", (current["id"],))
    elif year is not None:
        previous = effective_rates(connection, year)[current["id"]] if current else 0
        if "rate_bp" in payload and rate != previous:
            if connection.execute("SELECT 1 FROM year_closings WHERE year = ?", (year,)).fetchone():
                raise ApiError(409, f"{year} yılı kapatıldı; oranını değiştirmek için önce yılı yeniden açın")
            year_rate = (year, rate)
        rate = current["rate_bp"] if current else 0
    if behavior == "income" and current is not None:
        # Gelire çevrilen kategori senaryolarda yer almaz.
        connection.execute("DELETE FROM scenario_rules WHERE category_id = ?", (current["id"],))
    sort_order = payload.get("sort_order", current["sort_order"] if current else None)
    if sort_order is None:
        sort_order = connection.execute("SELECT COALESCE(MAX(sort_order), 0) + 10 FROM categories WHERE behavior <> 'income'").fetchone()[0]
    clean_int(sort_order, "Sıra", 0, 1_000_000)
    family = payload.get("is_family", bool(current["is_family"]) if current else False)
    if family not in (True, False):
        raise ApiError(400, "is_family alanı true/false olmalıdır")
    policy = connection.execute("SELECT is_family FROM category_types WHERE id = ?", (type_id,)).fetchone()[0]
    if policy is not None:
        if "category_type_id" in payload and "is_family" in payload and family != policy:
            raise ApiError(400, "Kategori ve tür sahipliği uyuşmuyor")
        family = policy
    if current and (family != current["is_family"] or behavior != current["behavior"]):
        if connection.execute("SELECT 1 FROM accounts WHERE saving_category_id = ?", (current["id"],)).fetchone():
            raise ApiError(409, "Bağlı birikim hesabı var. Yeni kategori oluşturun")
        if behavior != current["behavior"] and {behavior, current["behavior"]} != {"expense", "donation"} and connection.execute(
                "SELECT 1 FROM transactions WHERE category_id = :id UNION ALL SELECT 1 FROM recurring WHERE category_id = :id",
                {"id": current["id"]}).fetchone():
            raise ApiError(409, "İşlem geçmişi olan kategori için yeni türle ayrı bir kategori oluşturun")
    regular = payload.get("is_regular", bool(current["is_regular"]) if current else False)
    if regular not in (True, False):
        raise ApiError(400, "is_regular alanı true/false olmalıdır")
    return {
        "_year_rate": year_rate,
        # Pasif kategorinin payı bu yıldan başlayarak düşer; geçen yılın kapatılmamış planı değişmez.
        "inactive_from": None if active else current["inactive_from"] if current is not None and not current["active"] else clock.today().year,
        # Yeniden etkinleştirmede oran bütün yıllara döner; hepsi denetlenir.
        "_rate_year": None if current is not None and active and not current["active"] else year,
        "is_family": int(family),
        "is_regular": int(bool(regular) and behavior == "income"),
        "name": name,
        **resolve_group(connection, payload, current),
        "behavior": behavior,
        "category_type_id": type_id,
        "rate_bp": rate,
        "sort_order": sort_order,
        "active": active,
    }


def validate_scenario(connection: sqlite3.Connection, payload: object, current: sqlite3.Row | None) -> dict[str, object]:
    """Senaryo ve kategori kesintileri. rules verilirse senaryonun tüm kuralları onunla değiştirilir."""
    payload = require_object(payload)
    get = lambda field, default=None: payload.get(field, current[field] if current is not None else default)
    name = clean_name(get("name"), "Senaryo adı")
    for other in connection.execute("SELECT id, name FROM scenarios WHERE id IS NOT ?", (current["id"] if current is not None else None,)):
        if turkish_fold(other["name"]) == turkish_fold(name):
            raise ApiError(409, "Bu adla bir senaryo zaten var")
    note = get("note", "")
    note = "" if note is None else note
    if not isinstance(note, str):
        raise ApiError(400, "Not metin olmalıdır")
    if len(note.strip()) > 200:
        raise ApiError(400, "Not en fazla 200 karakter olmalıdır")
    values: dict[str, object] = {
        "name": name,
        "income_drop_bp": clean_int(get("income_drop_bp", 5000), "Gelir düşüşü", 0, 10000),
        "extra_income_minor": clean_int(get("extra_income_minor", 0), "Ek gelir", 0, MAX_AMOUNT_MINOR),
        "note": note.strip(),
        # Boşsa düşüş bütün aile gelirine, doluysa yalnız o üyenin gelirine uygulanır.
        "member_id": optional_ref(connection, "members", get("member_id"), "Üye", current["member_id"] if current is not None else None),
        "active_since": current["active_since"] if current is not None else None,
    }
    if "is_active" in payload:
        if payload["is_active"] not in (True, False):
            raise ApiError(400, "is_active alanı true/false olmalıdır")
        values["active_since"] = (values["active_since"] or clock.today().isoformat()) if payload["is_active"] else None
        if payload["is_active"]:  # aynı anda tek senaryo devrede olur
            connection.execute("UPDATE scenarios SET active_since = NULL WHERE id IS NOT ?", (current["id"] if current is not None else None,))
    rules = payload.get("rules")
    if rules is None and current is None:
        rules = []
    if rules is not None:
        if not isinstance(rules, list) or len(rules) > 500:
            raise ApiError(400, "rules liste olmalıdır")
        clean: dict[int, int] = {}
        for rule in rules:
            if not isinstance(rule, dict):
                raise ApiError(400, "Her kural nesne olmalıdır")
            category_id = rule.get("category_id")
            category = connection.execute("SELECT behavior FROM categories WHERE id = ?", (category_id,)).fetchone() \
                if isinstance(category_id, int) and not isinstance(category_id, bool) else None
            if category is None or category["behavior"] == "income":
                raise ApiError(400, "Kuraldaki kategori bulunamadı")
            if category_id in clean:
                raise ApiError(400, "Bir kategori için tek kural girilebilir")
            clean[category_id] = clean_int(rule.get("cut_bp"), "Kesinti", 0, 10000)
        values["_rules"] = {key: value for key, value in clean.items() if value}
    return values


def save_scenario_rules(connection: sqlite3.Connection, scenario_id: int, rules: dict[int, int]) -> None:
    connection.execute("DELETE FROM scenario_rules WHERE scenario_id = ?", (scenario_id,))
    connection.executemany("INSERT INTO scenario_rules (scenario_id, category_id, cut_bp) VALUES (?, ?, ?)",
                           [(scenario_id, category_id, cut) for category_id, cut in rules.items()])
