
from io import BytesIO
from zipfile import ZipFile, is_zipfile

from openpyxl import load_workbook

from app import app, db, Company, User


company_id = None


def make_platform_owner_client(owner_id):
    client = app.test_client()

    with client.session_transaction() as session:
        session["_user_id"] = str(owner_id)
        session["_fresh"] = True

    return client


try:
    # Create a temporary paused company.
    with app.app_context():
        owner = User.query.filter_by(
            email="sahildesai42375@gmail.com"
        ).first()

        if owner is None:
            raise RuntimeError("Platform Owner account not found.")

        owner_id = owner.id

        company = Company(
            name="TEMP EXPORT DOWNLOAD TEST",
            plant_type="Crusher Plant",
            status="paused"
        )

        db.session.add(company)
        db.session.commit()

        company_id = company.id

    base_path = (
        f"/platform/companies/{company_id}/export/"
    )

    # Test PDF.
    response = make_platform_owner_client(owner_id).get(
        base_path + "pdf"
    )

    print("\nPDF HTTP:", response.status_code)
    assert response.status_code == 200
    assert response.data.startswith(b"%PDF")
    print("PDF file validity: PASS")
    print("PDF size:", len(response.data), "bytes")

    # Test Excel.
    response = make_platform_owner_client(owner_id).get(
        base_path + "excel"
    )

    print("\nExcel HTTP:", response.status_code)
    assert response.status_code == 200
    assert is_zipfile(BytesIO(response.data))

    workbook = load_workbook(
        BytesIO(response.data),
        read_only=True,
        data_only=True
    )

    print("Excel worksheets:", workbook.sheetnames)
    assert len(workbook.sheetnames) >= 2
    workbook.close()

    print("Excel file validity: PASS")
    print("Excel size:", len(response.data), "bytes")

    # Test complete account ZIP.
    response = make_platform_owner_client(owner_id).get(
        base_path + "zip"
    )

    print("\nZIP HTTP:", response.status_code)
    assert response.status_code == 200
    assert is_zipfile(BytesIO(response.data))

    with ZipFile(BytesIO(response.data), "r") as archive:
        corrupt_file = archive.testzip()
        assert corrupt_file is None, (
            f"Corrupt ZIP entry: {corrupt_file}"
        )

        names = archive.namelist()
        print("ZIP contents:")

        for name in names:
            print(" -", name)

        required_files = {
            "company_account.pdf",
            "company_account.xlsx",
            "README.txt"
        }

        missing = required_files - set(names)

        assert not missing, (
            f"Missing ZIP files: {sorted(missing)}"
        )

        pdf_data = archive.read("company_account.pdf")
        excel_data = archive.read("company_account.xlsx")

        assert pdf_data.startswith(b"%PDF")
        assert is_zipfile(BytesIO(excel_data))

    print("ZIP integrity: PASS")
    print("PDF and Excel inside ZIP: PASS")
    print("ZIP size:", len(response.data), "bytes")

    print("\nALL THREE EXPORT FORMAT TESTS PASSED.")

finally:
    # Remove the temporary company.
    if company_id is not None:
        with app.app_context():
            test_company = db.session.get(
                Company,
                company_id
            )

            if test_company:
                db.session.delete(test_company)
                db.session.commit()

        print("\nTemporary test company removed.")
