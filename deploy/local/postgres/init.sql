-- Local only. Idempotent: runs on every `make up` (postgres-init service), so adding a service database
-- never needs a volume wipe. One database per service (ADR-0003): an owner role runs migrations, a
-- NOSUPERUSER NOBYPASSRLS runtime role gets table and sequence access through default privileges.
-- Passwords come from .env (make dev-env) via psql variables.

-- hello-service (M0 exit check)
SELECT 'CREATE ROLE hello_owner LOGIN NOSUPERUSER'
  WHERE NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'hello_owner') \gexec
SELECT 'CREATE ROLE hello_app LOGIN NOSUPERUSER NOBYPASSRLS'
  WHERE NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'hello_app') \gexec
ALTER ROLE hello_owner PASSWORD :'hello_owner_pw';
ALTER ROLE hello_app PASSWORD :'hello_app_pw';
SELECT 'CREATE DATABASE hello OWNER hello_owner'
  WHERE NOT EXISTS (SELECT 1 FROM pg_database WHERE datname = 'hello') \gexec

-- identity-service (M1)
SELECT 'CREATE ROLE identity_owner LOGIN NOSUPERUSER'
  WHERE NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'identity_owner') \gexec
SELECT 'CREATE ROLE identity_app LOGIN NOSUPERUSER NOBYPASSRLS'
  WHERE NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'identity_app') \gexec
ALTER ROLE identity_owner PASSWORD :'identity_owner_pw';
ALTER ROLE identity_app PASSWORD :'identity_app_pw';
SELECT 'CREATE DATABASE identity OWNER identity_owner'
  WHERE NOT EXISTS (SELECT 1 FROM pg_database WHERE datname = 'identity') \gexec

\connect hello
GRANT USAGE ON SCHEMA public TO hello_app;
ALTER DEFAULT PRIVILEGES FOR ROLE hello_owner IN SCHEMA public
  GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO hello_app;
ALTER DEFAULT PRIVILEGES FOR ROLE hello_owner IN SCHEMA public
  GRANT USAGE, SELECT ON SEQUENCES TO hello_app;

\connect identity
GRANT USAGE ON SCHEMA public TO identity_app;
ALTER DEFAULT PRIVILEGES FOR ROLE identity_owner IN SCHEMA public
  GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO identity_app;
ALTER DEFAULT PRIVILEGES FOR ROLE identity_owner IN SCHEMA public
  GRANT USAGE, SELECT ON SEQUENCES TO identity_app;
