#!/bin/sh
# Local only. One database per service (ADR-0003): an owner role runs migrations, a NOBYPASSRLS runtime role
# gets table access through default privileges. Passwords come from .env via docker-compose.yml.
set -eu
psql -v ON_ERROR_STOP=1 --username postgres \
  -v owner_pw="$HELLO_OWNER_PASSWORD" -v app_pw="$HELLO_APP_PASSWORD" <<'SQL'
CREATE ROLE hello_owner LOGIN NOSUPERUSER PASSWORD :'owner_pw';
CREATE ROLE hello_app LOGIN NOSUPERUSER NOBYPASSRLS PASSWORD :'app_pw';
CREATE DATABASE hello OWNER hello_owner;
\connect hello
GRANT USAGE ON SCHEMA public TO hello_app;
ALTER DEFAULT PRIVILEGES FOR ROLE hello_owner IN SCHEMA public
  GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO hello_app;
SQL
