"""Create login accounts in backend/users.json (run from the backend folder).

    .venv\\Scripts\\python manage_users.py demo
        creates the demo accounts below (overwrites users.json)
    .venv\\Scripts\\python manage_users.py add <username> <role> "<full name>" [company_id]
        adds or replaces one user; asks for the login password and the
        action password
    .venv\\Scripts\\python manage_users.py set-action <username>
        sets or changes a user's action password
    .venv\\Scripts\\python manage_users.py list

Two passwords per user:
  login password    to sign in
  action password   asked again before anything that changes data (and before
                    the AI features) on the hosted version; must differ from
                    the login password.  Not needed locally, where the app never
                    asks for it.

Roles: admin, operations, customs, agent.  Agents need the company_id of
their agent company (see the company table: 1-3 in the sample data).
"""

import getpass
import json
import sys

import bcrypt

from auth import ROLES, USERS_FILE, hash_password, load_users

DEMO = [  # username, role, name, company_id, password  (demo only, never in production)
    ("admin",     "admin",      "Harbour Master",             None, "admin123"),
    ("ops",       "operations", "Port Operations Officer",    None, "ops123"),
    ("customs",   "customs",    "A. Khan",                    None, "customs123"),
    ("seaways",   "agent",      "Seaways Shipping Agency",    1,    "agent123"),
    ("bluewater", "agent",      "Bluewater Maritime Agents",  2,    "agent123"),
]


def save(users: dict):
    USERS_FILE.write_text(json.dumps(users, indent=2), encoding="utf-8")


def user_entry(role, name, company_id, password):
    if role not in ROLES:
        sys.exit(f"Unknown role {role!r}; use one of {', '.join(ROLES)}.")
    if role == "agent" and company_id is None:
        sys.exit("An agent user needs the company_id of their agent company.")
    return {"name": name, "role": role, "company_id": company_id,
            "password_hash": hash_password(password), "active": True}


def ask_action_password(username: str, login_hash: str) -> str:
    """Ask twice; refuse one equal to the login password."""
    while True:
        pw = getpass.getpass(f"Action password for {username} (different from the login password): ")
        if len(pw) < 8:
            print("  Use at least 8 characters.")
            continue
        if bcrypt.checkpw(pw.encode(), login_hash.encode()):
            print("  That is the login password. Choose a different one.")
            continue
        if getpass.getpass("  Repeat it: ") != pw:
            print("  The two entries differ. Try again.")
            continue
        return hash_password(pw)


def main(args):
    if not args or args[0] == "list":
        for u, d in load_users().items():
            print(f"{u:12} {d['role']:11} {d['name']}" + (f"  (company {d['company_id']})" if d.get("company_id") else "")
                  + ("" if d.get("action_password_hash") else "  [no action password]"))
        return
    if args[0] == "demo":
        save({u: user_entry(r, n, c, p) for u, r, n, c, p in DEMO})
        print(f"Wrote {len(DEMO)} demo users to {USERS_FILE.name}:")
        for u, r, _, _, p in DEMO:
            print(f"  {u:10} / {p:11} ({r})")
        return
    if args[0] == "add" and len(args) in (4, 5):
        _, username, role, name, *rest = args
        company_id = int(rest[0]) if rest else None
        password = getpass.getpass(f"Password for {username}: ")
        users = load_users()
        entry = user_entry(role, name, company_id, password)
        entry["action_password_hash"] = ask_action_password(username, entry["password_hash"])
        users[username] = entry
        save(users)
        print(f"Saved {username} ({role}).")
        return
    if args[0] == "set-action" and len(args) == 2:
        users = load_users()
        if args[1] not in users:
            sys.exit(f"No user {args[1]!r}.")
        users[args[1]]["action_password_hash"] = ask_action_password(args[1], users[args[1]]["password_hash"])
        save(users)
        print(f"Action password set for {args[1]}.")
        return
    print(__doc__)


if __name__ == "__main__":
    main(sys.argv[1:])
