-- Runs once when the dev / CI PostgreSQL is created. The "banyan" database comes from the image;
-- the tests use their own database, and the test suite refuses any name not ending in _test.
CREATE DATABASE banyan_test OWNER banyan;
