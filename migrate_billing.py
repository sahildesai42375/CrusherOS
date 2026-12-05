
from sqlalchemy import inspect

from app import app, db


with app.app_context():

    columns = {
        column["name"]
        for column in inspect(db.engine).get_columns("billing")
    }

    with db.engine.begin() as connection:

        if "amount_paid" not in columns:
            connection.exec_driver_sql(
                "ALTER TABLE billing "
                "ADD COLUMN amount_paid FLOAT NOT NULL DEFAULT 0"
            )
            print("Added amount_paid column.")

        if "payment_status" not in columns:
            connection.exec_driver_sql(
                "ALTER TABLE billing "
                "ADD COLUMN payment_status VARCHAR(30) "
                "NOT NULL DEFAULT 'Unpaid'"
            )
            print("Added payment_status column.")

    print("Billing database migration completed successfully.")
