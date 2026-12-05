#!/usr/bin/env python3
"""Write CI PostGIS runtime credentials as a Kubernetes Secret."""

import argparse
import base64
import json
import re
import secrets
import sys


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("name")
    parser.add_argument("namespace")
    parser.add_argument("database")
    parser.add_argument("historical", choices=("true", "false"))
    args = parser.parse_args()
    if not re.fullmatch(r"[a-z_][a-z_0-9]{0,62}", args.database):
        parser.error("database must be a lowercase PostgreSQL identifier")

    values = {
        "ConnectionStrings__DefaultConnection": (
            f"Host=honua-postgis;Port=5432;Database={args.database};Username=honua;Password=ci-password"
        ),
        "HONUA_ADMIN_PASSWORD": "Aa1!" + secrets.token_hex(32),
    }
    if args.historical == "true":
        values["Security__ConnectionEncryption__MasterKey"] = secrets.token_hex(32)
    json.dump({
        "apiVersion": "v1",
        "kind": "Secret",
        "metadata": {"name": args.name, "namespace": args.namespace},
        "data": {key: base64.b64encode(value.encode()).decode() for key, value in values.items()},
    }, sys.stdout)
    sys.stdout.write("\n")


if __name__ == "__main__":
    main()
