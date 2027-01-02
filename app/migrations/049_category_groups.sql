-- NULL keeps legacy expense/donation ownership configurable per category.
ALTER TABLE category_types ADD COLUMN is_family INTEGER CHECK (is_family IN (0, 1));
UPDATE category_types SET is_family = CASE
    WHEN behavior IN ('reserve', 'investment_allocation') THEN 1
    WHEN behavior IN ('personal_goal', 'income') THEN 0 END;

CREATE TABLE category_groups (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL UNIQUE,
    active INTEGER NOT NULL DEFAULT 1 CHECK (active IN (0, 1)),
    sort_order INTEGER NOT NULL DEFAULT 0 CHECK (sort_order BETWEEN 0 AND 1000000)
);
-- Keep spelling and first appearance, including income and inactive categories.
INSERT INTO category_groups (name, sort_order)
SELECT group_name, 10 * ROW_NUMBER() OVER (ORDER BY first_position)
FROM (SELECT group_name, MIN(position) AS first_position FROM
      (SELECT group_name, ROW_NUMBER() OVER (ORDER BY behavior = 'income', sort_order, id) AS position FROM categories)
      GROUP BY group_name)
ORDER BY first_position;
ALTER TABLE categories ADD COLUMN category_group_id INTEGER REFERENCES category_groups(id);
UPDATE categories SET category_group_id = (SELECT id FROM category_groups WHERE name = categories.group_name);
-- NULL marks closings calculated under the legacy exclusion rule.
ALTER TABLE year_closings ADD COLUMN reserved_minor INTEGER;
