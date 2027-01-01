"""Yıllık planın düzeni: yıl ekleme ve silme, kategori grupları."""

from __future__ import annotations

import sqlite3

import access
import clock
from access import ApiError
from fields import MAX_DATE, MIN_DATE, clean_int, clean_name, require_object
from plan import check_rate_totals, effective_rates, keep_following_year, plan_years
from writes import apply_write

MAX_NEW_CATEGORIES = 50


def set_inflation(connection: sqlite3.Connection, payload: object, viewer: access.Viewer | None) -> dict[str, object]:
    """Yılın önceki yıla göre ortalama enflasyonu (onbinde); boş gönderilirse silinir."""
    payload = require_object(payload)
    year = clean_int(payload.get("year"), "Yıl", MIN_DATE.year, MAX_DATE.year)
    rate = payload.get("rate_bp")
    if rate is None:
        connection.execute("DELETE FROM inflation_rates WHERE year = ?", (year,))
    else:
        connection.execute("INSERT INTO inflation_rates (year, rate_bp) VALUES (?, ?) ON CONFLICT (year) DO UPDATE SET rate_bp = excluded.rate_bp",
                           (year, clean_int(rate, "Enflasyon", -5000, 100000)))
    return {"year": year, "rate_bp": rate}


def add_year(connection: sqlite3.Connection, payload: object, viewer: access.Viewer | None) -> dict[str, object]:
    """Yılı plana ekler. Verilmeyen oranlar önceki yıldan kopyalanır; yeni kategoriler aynı istekte eklenebilir."""
    payload = require_object(payload)
    year = clean_int(payload.get("year"), "Yıl", MIN_DATE.year, MAX_DATE.year)
    if year in plan_years(connection):
        raise ApiError(409, f"{year} yılı zaten ekli")
    chosen = payload.get("rates") or {}
    added = payload.get("categories") or []
    if not isinstance(chosen, dict) or not isinstance(added, list) or len(added) > MAX_NEW_CATEGORIES:
        raise ApiError(400, "Oranlar ve kategoriler okunamadı")
    current = effective_rates(connection, year)
    active = [row[0] for row in connection.execute("SELECT id FROM categories WHERE active = 1 AND behavior <> 'income'")]
    if set(chosen) - {str(category_id) for category_id in active}:
        raise ApiError(400, "Oranı girilen kategori bulunamadı")
    keep_following_year(connection, year, active)
    connection.execute("INSERT INTO plan_years (year) VALUES (?)", (year,))
    for category_id in active:
        rate = clean_int(chosen.get(str(category_id), current[category_id]), "Oran", 0, 10000)
        connection.execute("INSERT OR REPLACE INTO year_rates (year, category_id, rate_bp) VALUES (?, ?, ?)", (year, category_id, rate))
    check_rate_totals(connection, year)
    for category in added:
        apply_write(connection, "POST", "categories", None, {**require_object(category), "year": year}, viewer)
    return {"year": year}


def remove_year(connection: sqlite3.Connection, year: int) -> dict[str, object]:
    """Yanlış eklenen yılı plandan kaldırır. Kaydı olan ya da kapatılmış yıl kalır."""
    years = plan_years(connection)
    if year not in years:
        raise ApiError(404, f"{year} yılı planda yok")
    if connection.execute("SELECT 1 FROM year_closings WHERE year = ?", (year,)).fetchone():
        raise ApiError(409, f"{year} yılı kapatılmış; silmek için önce yeniden açın")
    if len(years) == 1:
        raise ApiError(409, "Planda en az bir yıl kalmalıdır")
    # Taksitler sonraki yıla kendiliğinden kayıt yazar; henüz başlamamış yıl onlara rağmen silinebilir.
    if year <= clock.today().year and connection.execute(
            "SELECT 1 FROM transactions WHERE transaction_date BETWEEN ? AND ? LIMIT 1", (f"{year}-01-01", f"{year}-12-31")).fetchone():
        raise ApiError(409, f"{year} yılında kayıt var; planı silinemez")
    keep_following_year(connection, year, [row[0] for row in connection.execute("SELECT id FROM categories WHERE behavior <> 'income'")])
    connection.execute("DELETE FROM year_rates WHERE year = ?", (year,))
    connection.execute("DELETE FROM plan_years WHERE year = ?", (year,))
    return {"deleted_year": year}


def change_group(connection: sqlite3.Connection, payload: object, viewer: access.Viewer | None) -> dict[str, object]:
    """Compatibility endpoint. A group operation never deletes categories."""
    if viewer is not None and not viewer.is_admin:
        raise ApiError(403, access.NOT_ALLOWED)
    payload = require_object(payload)
    name = clean_name(payload.get("name"), "Grup")
    group = connection.execute("SELECT * FROM category_groups WHERE name = ?", (payload["name"],)).fetchone()
    if not group:
        group = connection.execute("SELECT g.* FROM category_groups g JOIN categories c ON c.category_group_id = g.id"
                                   " WHERE c.group_name = ?", (payload["name"],)).fetchone()
    if not group:
        raise ApiError(404, "Grup bulunamadı")
    if payload.get("remove") is True:
        return apply_write(connection, "DELETE", "category_groups", group["id"], {}, viewer)[1]
    new_name = clean_name(payload.get("new_name", name), "Grup")
    apply_write(connection, "PUT", "category_groups", group["id"], {"name": new_name}, viewer)
    if "position" in payload:
        ids = [r[0] for r in connection.execute("SELECT id FROM category_groups WHERE id <> ? ORDER BY sort_order,id", (group["id"],))]
        ids.insert(clean_int(payload["position"], "Sıra", 0, 1000000), group["id"])
        connection.executemany("UPDATE category_groups SET sort_order = ? WHERE id = ?", enumerate(ids, 1))
    return {"name": new_name}
