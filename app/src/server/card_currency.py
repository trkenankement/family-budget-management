"""Kart borçlarını banka ekstre biriminde tutar. Rapor tutarı ikinci bir hareket değildir."""
from access import ApiError
from currency_projection import base_currency
from fields import MAX_AMOUNT_MINOR, clean_int, div_round, parse_iso_date

COLUMNS = ("card_unit", "card_minor", "card_rate_date", "card_settled_minor")


def positions(connection, card, day, cut=None, exclude=None):
    """Ekstre, ödeme ve bugünkü açık borç. İleri taksitler yalnız limit hesabındadır."""
    unit = base_currency(connection)
    rows = connection.execute("""
        SELECT *, CASE WHEN target_account_id = :id THEN 1 ELSE 0 END AS incoming
        FROM transactions WHERE (account_id = :id OR target_account_id = :id)
        AND transaction_date BETWEEN :start AND :day AND id IS NOT :exclude
        ORDER BY transaction_date, id""", {"id": card["id"], "start": card["opening_date"] or "2000-01-01",
                                          "day": day, "exclude": exclude})
    totals = {}

    def add(code, native, booked, date):
        part = totals.setdefault(code, dict(unit=code, debt_minor=0, booked_minor=0, statement_minor=0, credited_minor=0))
        part["debt_minor"] += native
        part["booked_minor"] += booked
        if cut and date <= cut:
            part["statement_minor"] += native
        elif native < 0:
            part["credited_minor"] -= native

    if (card["opening_date"] or "") <= day:
        add(unit, -card["opening_balance_minor"], -card["opening_balance_minor"], card["opening_date"] or "")
    for row in rows:
        sign = -1 if row["incoming"] or row["transaction_type"] == "income" else 1
        add(row["card_unit"] or unit, sign * (row["card_minor"] or row["amount_minor"]),
            sign * (row["card_settled_minor"] if row["card_settled_minor"] is not None else row["amount_minor"]),
            row["transaction_date"])
    for part in totals.values():
        part["statement_minor"] = max(0, part["statement_minor"])
        part["remaining_minor"] = max(0, part["statement_minor"] - part["credited_minor"])
        part["paid_minor"] = part["statement_minor"] - part["remaining_minor"]
    return totals


def validate(connection, data, account, target, day, amount, refund, original, existing, rule):
    unit = data.get("card_unit")
    if existing is not None and "card_unit" in existing.keys() and existing["card_unit"]:
        raise ApiError(409, "Döviz ekstresi kaydını değiştirmek için önce ilgili hareketi geri alın")
    if unit in (None, ""):
        if data.get("card_minor") is not None or data.get("card_rate_date") is not None or (
                original is not None and "card_unit" in original.keys() and original["card_unit"]):
            raise ApiError(400, "Ekstre para birimi eksik")
        return {}
    if existing is not None:
        raise ApiError(409, "Mevcut hareketin ekstre para birimi değiştirilemez")
    if unit not in ("TRY", "EUR", "USD", "GBP") or unit == base_currency(connection):
        raise ApiError(400, "Ekstre para birimi geçersiz")
    payment = target is not None
    card = target if payment else account
    if (card["kind"] != "kredi_karti" or not card["track_balance"] or (card["opening_date"] or "") > day
            or rule is not None or data.get("repeat") not in (None, "", "none") or "splits" in data
            or (payment and not data.get("card_payment")) or (not payment and data["transaction_type"] not in ("expense", "refund"))):
        raise ApiError(400, "Döviz ekstresi için bakiyesi izlenen kart ve uygun işlem seçin")
    native = clean_int(data.get("card_minor"), "Ekstre tutarı", 1, MAX_AMOUNT_MINOR)
    date = parse_iso_date(data.get("card_rate_date"), "Kur tarihi").isoformat()
    if date > day:
        raise ApiError(400, "Kur tarihi işlemden sonra olamaz")
    settled = None
    if payment:
        part = positions(connection, card, day).get(unit)
        if not part or native > part["debt_minor"] or part["booked_minor"] <= 0:
            raise ApiError(400, "Ödeme seçilen para birimindeki borcu aşamaz")
        # Son ödeme kalan kuruşu da kapatır. Kur farkı harcama değildir.
        settled = div_round(part["booked_minor"] * native, part["debt_minor"])
        if native < part["debt_minor"]:
            settled = min(settled, part["booked_minor"] - 1)
    if original is not None:
        if original["card_unit"] != unit or original["account_id"] != card["id"]:
            raise ApiError(400, "İade kartı ve ekstre para birimi harcamayla uyuşmuyor")
        available = connection.execute(
            "SELECT SUM(card_minor) FROM transactions WHERE id = :id OR installment_group = :id OR refund_of = :id",
            {"id": original["id"]}).fetchone()[0]
        if native > available:
            raise ApiError(400, "İade ekstredeki harcamayı aşamaz")
        # İade sonrasında ekstre borcu sıfırken TL borcu kalmasın.
        remaining_base = connection.execute(
            "SELECT SUM(amount_minor) FROM transactions WHERE id = :id OR installment_group = :id OR refund_of = :id",
            {"id": original["id"]}).fetchone()[0]
        if (native == available) != (amount == remaining_base):
            raise ApiError(400, "Tam iadede iki tutarı da kapatın. Kur farkını ayrıca kaydedin")
    return dict(card_unit=unit, card_minor=-native if refund else native, card_rate_date=date, card_settled_minor=settled)
