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

-- merchant-service (M2)
SELECT 'CREATE ROLE merchant_owner LOGIN NOSUPERUSER'
  WHERE NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'merchant_owner') \gexec
SELECT 'CREATE ROLE merchant_app LOGIN NOSUPERUSER NOBYPASSRLS'
  WHERE NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'merchant_app') \gexec
ALTER ROLE merchant_owner PASSWORD :'merchant_owner_pw';
ALTER ROLE merchant_app PASSWORD :'merchant_app_pw';
SELECT 'CREATE DATABASE merchant OWNER merchant_owner'
  WHERE NOT EXISTS (SELECT 1 FROM pg_database WHERE datname = 'merchant') \gexec

-- order-service (M2); database `orders`, roles order_*
SELECT 'CREATE ROLE order_owner LOGIN NOSUPERUSER'
  WHERE NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'order_owner') \gexec
SELECT 'CREATE ROLE order_app LOGIN NOSUPERUSER NOBYPASSRLS'
  WHERE NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'order_app') \gexec
ALTER ROLE order_owner PASSWORD :'order_owner_pw';
ALTER ROLE order_app PASSWORD :'order_app_pw';
SELECT 'CREATE DATABASE orders OWNER order_owner'
  WHERE NOT EXISTS (SELECT 1 FROM pg_database WHERE datname = 'orders') \gexec

-- verification-service (M2)
SELECT 'CREATE ROLE verification_owner LOGIN NOSUPERUSER'
  WHERE NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'verification_owner') \gexec
SELECT 'CREATE ROLE verification_app LOGIN NOSUPERUSER NOBYPASSRLS'
  WHERE NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'verification_app') \gexec
ALTER ROLE verification_owner PASSWORD :'verification_owner_pw';
ALTER ROLE verification_app PASSWORD :'verification_app_pw';
SELECT 'CREATE DATABASE verification OWNER verification_owner'
  WHERE NOT EXISTS (SELECT 1 FROM pg_database WHERE datname = 'verification') \gexec

-- matching-service (M2)
SELECT 'CREATE ROLE matching_owner LOGIN NOSUPERUSER'
  WHERE NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'matching_owner') \gexec
SELECT 'CREATE ROLE matching_app LOGIN NOSUPERUSER NOBYPASSRLS'
  WHERE NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'matching_app') \gexec
ALTER ROLE matching_owner PASSWORD :'matching_owner_pw';
ALTER ROLE matching_app PASSWORD :'matching_app_pw';
SELECT 'CREATE DATABASE matching OWNER matching_owner'
  WHERE NOT EXISTS (SELECT 1 FROM pg_database WHERE datname = 'matching') \gexec

-- webhook-service (M3)
SELECT 'CREATE ROLE webhook_owner LOGIN NOSUPERUSER'
  WHERE NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'webhook_owner') \gexec
SELECT 'CREATE ROLE webhook_app LOGIN NOSUPERUSER NOBYPASSRLS'
  WHERE NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'webhook_app') \gexec
ALTER ROLE webhook_owner PASSWORD :'webhook_owner_pw';
ALTER ROLE webhook_app PASSWORD :'webhook_app_pw';
SELECT 'CREATE DATABASE webhook OWNER webhook_owner'
  WHERE NOT EXISTS (SELECT 1 FROM pg_database WHERE datname = 'webhook') \gexec

-- ledger-service (M3); its migration revokes UPDATE/DELETE/TRUNCATE on the ledger tables
SELECT 'CREATE ROLE ledger_owner LOGIN NOSUPERUSER'
  WHERE NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'ledger_owner') \gexec
SELECT 'CREATE ROLE ledger_app LOGIN NOSUPERUSER NOBYPASSRLS'
  WHERE NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'ledger_app') \gexec
ALTER ROLE ledger_owner PASSWORD :'ledger_owner_pw';
ALTER ROLE ledger_app PASSWORD :'ledger_app_pw';
SELECT 'CREATE DATABASE ledger OWNER ledger_owner'
  WHERE NOT EXISTS (SELECT 1 FROM pg_database WHERE datname = 'ledger') \gexec

-- notification-service (M3)
SELECT 'CREATE ROLE notification_owner LOGIN NOSUPERUSER'
  WHERE NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'notification_owner') \gexec
SELECT 'CREATE ROLE notification_app LOGIN NOSUPERUSER NOBYPASSRLS'
  WHERE NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'notification_app') \gexec
ALTER ROLE notification_owner PASSWORD :'notification_owner_pw';
ALTER ROLE notification_app PASSWORD :'notification_app_pw';
SELECT 'CREATE DATABASE notification OWNER notification_owner'
  WHERE NOT EXISTS (SELECT 1 FROM pg_database WHERE datname = 'notification') \gexec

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

\connect merchant
GRANT USAGE ON SCHEMA public TO merchant_app;
ALTER DEFAULT PRIVILEGES FOR ROLE merchant_owner IN SCHEMA public
  GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO merchant_app;
ALTER DEFAULT PRIVILEGES FOR ROLE merchant_owner IN SCHEMA public
  GRANT USAGE, SELECT ON SEQUENCES TO merchant_app;

\connect orders
GRANT USAGE ON SCHEMA public TO order_app;
ALTER DEFAULT PRIVILEGES FOR ROLE order_owner IN SCHEMA public
  GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO order_app;
ALTER DEFAULT PRIVILEGES FOR ROLE order_owner IN SCHEMA public
  GRANT USAGE, SELECT ON SEQUENCES TO order_app;

\connect verification
GRANT USAGE ON SCHEMA public TO verification_app;
ALTER DEFAULT PRIVILEGES FOR ROLE verification_owner IN SCHEMA public
  GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO verification_app;
ALTER DEFAULT PRIVILEGES FOR ROLE verification_owner IN SCHEMA public
  GRANT USAGE, SELECT ON SEQUENCES TO verification_app;

\connect matching
GRANT USAGE ON SCHEMA public TO matching_app;
ALTER DEFAULT PRIVILEGES FOR ROLE matching_owner IN SCHEMA public
  GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO matching_app;
ALTER DEFAULT PRIVILEGES FOR ROLE matching_owner IN SCHEMA public
  GRANT USAGE, SELECT ON SEQUENCES TO matching_app;

\connect webhook
GRANT USAGE ON SCHEMA public TO webhook_app;
ALTER DEFAULT PRIVILEGES FOR ROLE webhook_owner IN SCHEMA public
  GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO webhook_app;
ALTER DEFAULT PRIVILEGES FOR ROLE webhook_owner IN SCHEMA public
  GRANT USAGE, SELECT ON SEQUENCES TO webhook_app;

\connect ledger
GRANT USAGE ON SCHEMA public TO ledger_app;
ALTER DEFAULT PRIVILEGES FOR ROLE ledger_owner IN SCHEMA public
  GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO ledger_app;
ALTER DEFAULT PRIVILEGES FOR ROLE ledger_owner IN SCHEMA public
  GRANT USAGE, SELECT ON SEQUENCES TO ledger_app;

\connect notification
GRANT USAGE ON SCHEMA public TO notification_app;
ALTER DEFAULT PRIVILEGES FOR ROLE notification_owner IN SCHEMA public
  GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO notification_app;
ALTER DEFAULT PRIVILEGES FOR ROLE notification_owner IN SCHEMA public
  GRANT USAGE, SELECT ON SEQUENCES TO notification_app;
