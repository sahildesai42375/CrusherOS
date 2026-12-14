
from app import (
    app,
    Company,
    COMPANY_EXPORT_MODELS,
    collect_company_export_data
)

FORBIDDEN_FIELDS = {
    "password_hash",
    "is_platform_owner",
    "token_hash",
    "token_expires_at",
    "otp_hash",
    "otp_expires_at",
    "otp_attempts"
}

with app.app_context():

    companies = Company.query.order_by(
        Company.id.asc()
    ).all()

    if not companies:
        raise RuntimeError("No companies found for testing.")

    print("Companies checked:", len(companies))

    for company in companies:

        datasets = collect_company_export_data(company)

        # Check company information.
        name, columns, rows = datasets[0]

        assert name == "Company"
        assert len(rows) == 1
        assert rows[0]["id"] == company.id

        total_records = 0

        # Check every exported model.
        for sheet_name, model, excluded in COMPANY_EXPORT_MODELS:

            dataset = next(
                item for item in datasets
                if item[0] == sheet_name
            )

            _, exported_columns, exported_rows = dataset

            # Ensure secret fields are excluded.
            leaked_fields = (
                set(exported_columns) & FORBIDDEN_FIELDS
            )

            assert not leaked_fields, (
                f"{sheet_name}: sensitive fields found: "
                f"{sorted(leaked_fields)}"
            )

            # Ensure company_id is included for isolation checks.
            assert "company_id" in exported_columns, (
                f"{sheet_name}: company_id missing."
            )

            # Every exported record must belong to this company.
            for row in exported_rows:
                assert row["company_id"] == company.id, (
                    f"DATA ISOLATION FAILURE: {sheet_name}, "
                    f"company ID {company.id}"
                )

            total_records += len(exported_rows)

        print(
            f"Company ID {company.id}: PASS "
            f"({len(datasets) - 1} data sheets, "
            f"{total_records} records)"
        )

    print("\nALL COMPANY DATA ISOLATION TESTS PASSED.")
    print("Sensitive authentication fields excluded.")
