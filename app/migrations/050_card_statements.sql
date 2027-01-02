-- Unmarked rows retain the household currency. A payment can debit more/less
-- cash than the booked debt it releases when the bank exchange rate changes.
ALTER TABLE transactions ADD COLUMN card_unit TEXT CHECK (card_unit IN ('TRY','USD','EUR','GBP'));
ALTER TABLE transactions ADD COLUMN card_minor INTEGER;
ALTER TABLE transactions ADD COLUMN card_rate_date TEXT;
ALTER TABLE transactions ADD COLUMN card_settled_minor INTEGER;
