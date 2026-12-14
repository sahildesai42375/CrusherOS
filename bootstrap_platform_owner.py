"""
One-time secure bootstrap for the Singapore CrusherOS Platform Owner.

Run locally from the CrusherOS project folder:
    python bootstrap_platform_owner.py

The Neon connection URL is read directly from the Windows clipboard; the password is entered with hidden terminal input.
No credentials are saved to this file or printed.
"""
import getpass
import os
import sys
from urllib.parse import urlparse


def main():
    print("\nCrusherOS — Singapore Platform Owner setup")
    print("This script only accepts a Neon Singapore PostgreSQL connection.\n")

    print("Copy the complete Neon connection URI from the Neon dashboard.")
    input("After copying it, return here and press Enter (do not paste into CMD): ")
    try:
        import tkinter as tk
        clipboard_root = tk.Tk()
        clipboard_root.withdraw()
        database_url = clipboard_root.clipboard_get().strip()
        clipboard_root.destroy()
    except Exception:
        print("Could not read the clipboard. Copy the URI again and retry.")
        return 1

    if not database_url:
        print("No database URL entered. Nothing was changed.")
        return 1

    normalized_url = database_url
    if normalized_url.startswith("postgres://"):
        normalized_url = "postgresql://" + normalized_url[len("postgres://"):]
    parsed = urlparse(normalized_url)

    if parsed.scheme not in ("postgresql", "postgresql+psycopg"):
        print("Rejected: this must be a PostgreSQL connection URL.")
        return 1

    host = (parsed.hostname or "").lower()
    if "neon.tech" not in host or "ap-southeast-1" not in host:
        print("Rejected: this must be the Neon Singapore database host.")
        return 1

    print(f"Verified database host: {host}")
    confirmation = input('Type SINGAPORE to confirm this target: ').strip()
    if confirmation != "SINGAPORE":
        print("Confirmation did not match. Nothing was changed.")
        return 1

    print("\nType your new password manually; Ctrl+V may not work in hidden CMD prompts.")
    password = getpass.getpass("Create a strong Platform Owner password (hidden): ")
    if len(password) < 12:
        print("Use at least 12 characters. Nothing was changed.")
        return 1
    password_confirm = getpass.getpass("Re-enter the password (hidden): ")
    if password != password_confirm:
        print("Passwords did not match. Nothing was changed.")
        return 1

    # Set configuration before importing the Flask application.
    os.environ["DATABASE_URL"] = normalized_url
    os.environ["CRUSHEROS_ENV"] = "development"
    os.environ.pop("SECRET_KEY", None)

    try:
        from app import app, db, Company, User
        from sqlalchemy import func
    except Exception as exc:
        print(f"Could not load CrusherOS: {type(exc).__name__}: {exc}")
        return 1

    email = "sahildesai42375@gmail.com"

    try:
        with app.app_context():
            if db.engine.dialect.name != "postgresql":
                print("Safety check failed: connected database is not PostgreSQL.")
                return 1

            total_users = db.session.scalar(
                db.select(func.count()).select_from(User)
            ) or 0
            existing_user = db.session.scalar(
                db.select(User).filter_by(email=email)
            )

            if existing_user:
                print("The Platform Owner email already exists. No changes were made.")
                return 1
            if total_users != 0:
                print(
                    f"Safety check failed: database already has {total_users} user(s). "
                    "No account was created."
                )
                return 1

            company = db.session.scalar(
                db.select(Company).filter_by(name="CrusherOS")
            )
            if company is None:
                company = Company(
                    name="CrusherOS",
                    plant_type="Crusher Plant"
                )
                db.session.add(company)
                db.session.flush()
            elif company.plant_type != "Crusher Plant":
                print("A company named CrusherOS exists with a different plant type. No changes were made.")
                return 1

            owner = User(
                full_name="Sahil",
                email=email,
                role="owner",
                is_platform_owner=True,
                company_id=company.id
            )
            owner.set_password(password)
            db.session.add(owner)
            db.session.commit()

            print("\nSUCCESS: Singapore Platform Owner account created.")
            print("Company: CrusherOS")
            print("Plant name / administrator name: Sahil")
            print(f"Login email: {email}")
            print("Password: saved securely as a password hash; not displayed.")
            print("You can now sign in at https://crusheros-singapore.onrender.com")
            return 0

    except Exception as exc:
        db.session.rollback()
        print(f"Setup failed; database transaction was rolled back: {type(exc).__name__}: {exc}")
        return 1
    finally:
        # Reduce accidental retention in this script's variables.
        password = None
        password_confirm = None
        database_url = None
        normalized_url = None


if __name__ == "__main__":
    sys.exit(main())
