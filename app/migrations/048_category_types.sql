-- Named category types are household definitions. Existing categories retain their financial behavior.
CREATE TABLE category_types (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL UNIQUE COLLATE NOCASE CHECK (length(trim(name)) BETWEEN 1 AND 40),
    behavior TEXT NOT NULL CHECK (behavior IN ('expense', 'donation', 'reserve', 'investment_allocation', 'personal_goal', 'income')),
    active INTEGER NOT NULL DEFAULT 1 CHECK (active IN (0, 1)),
    sort_order INTEGER NOT NULL DEFAULT 0 CHECK (sort_order BETWEEN 0 AND 1000000)
);

INSERT INTO category_types (name, behavior, sort_order) VALUES
    ('Harcama', 'expense', 10),
    ('Bağış', 'donation', 20),
    ('Birikim', 'reserve', 30),
    ('Yatırım payı', 'investment_allocation', 40),
    ('Kişisel hedef', 'personal_goal', 50),
    ('Gelir', 'income', 60);

ALTER TABLE categories ADD COLUMN category_type_id INTEGER REFERENCES category_types(id);
UPDATE categories SET category_type_id = (SELECT id FROM category_types WHERE category_types.behavior = categories.behavior);
