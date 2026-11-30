"""Refuse names that would break IDs, subjects or SQL identifiers."""

import re
import sys

service = "{{ cookiecutter.service_name }}"
domain = "{{ cookiecutter.domain }}"
if not re.fullmatch(r"[a-z][a-z0-9-]{1,40}", service):
    sys.exit(f"service_name {service!r} must match [a-z][a-z0-9-]{{1,40}}")
if not re.fullmatch(r"[a-z][a-z_]{1,30}", domain):
    sys.exit(f"domain {domain!r} must match [a-z][a-z_]{{1,30}}")
