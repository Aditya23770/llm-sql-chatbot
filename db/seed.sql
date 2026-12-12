-- Demo store for Data-Whisperer. Safe to re-run: drops and recreates the three tables.
-- Load with:  psql "$DB_URL" -f db/seed.sql

DROP TABLE IF EXISTS orders;
DROP TABLE IF EXISTS products;
DROP TABLE IF EXISTS customers;

CREATE TABLE customers (
    customer_id  SERIAL PRIMARY KEY,
    name         VARCHAR(255) NOT NULL,
    gender       VARCHAR(50),
    location     VARCHAR(255),
    age          INTEGER,
    signup_date  DATE NOT NULL DEFAULT CURRENT_DATE
);

CREATE TABLE products (
    product_id  SERIAL PRIMARY KEY,
    name        VARCHAR(255) NOT NULL,
    category    VARCHAR(100) NOT NULL,
    price       NUMERIC(10, 2) NOT NULL CHECK (price >= 0)
);

CREATE TABLE orders (
    order_id     SERIAL PRIMARY KEY,
    customer_id  INTEGER NOT NULL REFERENCES customers(customer_id),
    product_id   INTEGER NOT NULL REFERENCES products(product_id),
    quantity     INTEGER NOT NULL CHECK (quantity > 0),
    order_date   DATE NOT NULL,
    status       VARCHAR(20) NOT NULL CHECK (status IN ('delivered', 'shipped', 'cancelled'))
);

INSERT INTO customers (name, gender, location, age, signup_date) VALUES
('Aisha Khan', 'Female', 'Mumbai', 29, CURRENT_DATE - 400),
('Rohan Sharma', 'Male', 'Delhi', 34, CURRENT_DATE - 380),
('Priya Singh', 'Female', 'Bangalore', 26, CURRENT_DATE - 350),
('Arjun Mehta', 'Male', 'Mumbai', 41, CURRENT_DATE - 330),
('Sneha Reddy', 'Female', 'Hyderabad', 31, CURRENT_DATE - 300),
('Vikram Patel', 'Male', 'Ahmedabad', 38, CURRENT_DATE - 280),
('Ananya Joshi', 'Female', 'Mumbai', 24, CURRENT_DATE - 250),
('Karan Malhotra', 'Male', 'Delhi', 45, CURRENT_DATE - 220),
('Meera Nair', 'Female', 'Kochi', 33, CURRENT_DATE - 200),
('Rahul Verma', 'Male', 'Bangalore', 28, CURRENT_DATE - 180),
('Ishita Banerjee', 'Female', 'Kolkata', 36, CURRENT_DATE - 160),
('Aditya Rao', 'Male', 'Pune', 27, CURRENT_DATE - 140),
('Neha Gupta', 'Female', 'Delhi', 30, CURRENT_DATE - 120),
('Siddharth Iyer', 'Male', 'Chennai', 39, CURRENT_DATE - 100),
('Pooja Desai', 'Female', 'Ahmedabad', 25, CURRENT_DATE - 80),
('Farhan Ali', 'Male', 'Hyderabad', 32, CURRENT_DATE - 60),
('Kavya Menon', 'Female', 'Bangalore', 23, CURRENT_DATE - 40),
('Manish Kumar', 'Male', 'Patna', 47, CURRENT_DATE - 20);

INSERT INTO products (name, category, price) VALUES
('Wireless Earbuds', 'Audio', 1999.00),
('Over-Ear Headphones', 'Audio', 3499.00),
('Bluetooth Speaker', 'Audio', 2499.00),
('20W Fast Charger', 'Chargers', 899.00),
('65W GaN Charger', 'Chargers', 2199.00),
('Silicone Case', 'Cases', 399.00),
('Rugged Case', 'Cases', 799.00),
('USB-C Cable 1m', 'Cables', 299.00),
('Braided USB-C Cable 2m', 'Cables', 549.00),
('10000mAh Power Bank', 'Power Banks', 1499.00);

-- 60 deterministic orders spread over the last ~6 months. Customers 17 and 18 never order.
INSERT INTO orders (customer_id, product_id, quantity, order_date, status)
SELECT
    1 + (g * 7) % 16,
    1 + (g * 3) % 10,
    1 + g % 3,
    CURRENT_DATE - (g * 3),
    CASE WHEN g % 11 = 0 THEN 'cancelled' WHEN g % 4 = 0 THEN 'shipped' ELSE 'delivered' END
FROM generate_series(1, 60) AS g;

-- A least-privilege role for the app (run once as the database owner, then use it in DB_URL):
--   CREATE ROLE chatbot_reader LOGIN PASSWORD '<choose-a-password>';
--   GRANT USAGE ON SCHEMA public TO chatbot_reader;
--   GRANT SELECT ON ALL TABLES IN SCHEMA public TO chatbot_reader;
