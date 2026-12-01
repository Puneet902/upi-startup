# Rule tests for directupi.yml: `semgrep --test .semgrep/`. Not real code.
# ruff: noqa
import datetime
import random
import secrets
import ssl
import subprocess
from decimal import Decimal

import jwt
import requests
import sqlalchemy as sa
from sqlalchemy import BigInteger, Column, Float, Numeric, text

# ruleid: paise-must-be-int
amount_paise: float = 1.0
# ruleid: paise-must-be-int
fee_paise: Decimal
# ruleid: paise-must-be-int
total_paise = float("4.5")
# ok: paise-must-be-int
amount_paise_ok: int = 450
# ok: paise-must-be-int
ratio: float = 0.5

# ruleid: no-float-money-columns
c1 = Column("amount_paise", Float, nullable=False)
# ruleid: no-float-money-columns
c2 = sa.Column("amount_paise", sa.Numeric, nullable=False)
# ok: no-float-money-columns
c3 = Column("amount_paise", BigInteger, nullable=False)

# ruleid: tls-verification-disabled
requests.get("https://x", verify=False)
# ruleid: tls-verification-disabled
ctx = ssl._create_unverified_context()
# ok: tls-verification-disabled
requests.get("https://x", timeout=2)

# ruleid: subprocess-shell
subprocess.run("git status", shell=True)
# ok: subprocess-shell
subprocess.run(["git", "status"], check=False)

name = "x"
# ruleid: sql-built-from-strings
text(f"SELECT * FROM t WHERE name = '{name}'")
# ruleid: sql-built-from-strings
text("SELECT * FROM t WHERE name = '%s'" % name)
# ok: sql-built-from-strings
text("SELECT * FROM t WHERE name = :name")

# ruleid: insecure-random
token = random.getrandbits(64)
# ok: insecure-random
token_ok = secrets.token_urlsafe(16)

# ruleid: jwt-decode-without-algorithms
jwt.decode("t", "k")
# ok: jwt-decode-without-algorithms
jwt.decode("t", "k", algorithms=["EdDSA"])
# ok: jwt-decode-without-algorithms
jwt.decode("t", options={"verify_signature": False})

# ruleid: naive-datetime
now = datetime.datetime.utcnow()
# ok: naive-datetime
now_ok = datetime.datetime.now(datetime.UTC)
