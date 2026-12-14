
import os
from io import BytesIO
from zipfile import ZipFile, is_zipfile

from app import app, db, Company, User, Weighment, UPLOAD_FOLDER


company_id = None
weighment_id = None
photo_filename = None
expected_photo_bytes = None


try:
    # Create temporary test data.
    with app.app_context():
        owner = User.query.filter_by(
            email="sahildesai42375@gmail.com"
        ).first()

        if owner is None:
            raise RuntimeError("Platform Owner not found.")

        source_record = None

        photo_records = Weighment.query.filter(
            Weighment.vehicle_photo.isnot(None),
            Weighment.vehicle_photo != ""
        ).all()

        for candidate in photo_records:
            filename = os.path.basename(
                candidate.vehicle_photo or ""
            )

            photo_path = os.path.join(
                UPLOAD_FOLDER,
                filename
            )

            if filename and os.path.isfile(photo_path):
                source_record = candidate
                photo_filename = filename
                break

        if source_record is None:
            raise RuntimeError(
                "No existing weighbridge photo file was found."
            )

        photo_path = os.path.join(
            UPLOAD_FOLDER,
            photo_filename
        )

        with open(photo_path, "rb") as photo_file:
            expected_photo_bytes = photo_file.read()

        company = Company(
            name="TEMP PHOTO EXPORT TEST",
            plant_type="Crusher Plant",
            status="paused"
        )

        db.session.add(company)
        db.session.flush()

        company_id = company.id

        # Copy the source record's fields into a temporary record.
        # The original record is not changed.
        record_values = {}

        for column in Weighment.__table__.columns:
            if column.name in {
                "id",
                "company_id",
                "deleted_at",
                "deleted_by"
            }:
                continue

            record_values[column.name] = getattr(
                source_record,
                column.name
            )

        test_record = Weighment(
            company_id=company_id,
            **record_values
        )

        db.session.add(test_record)
        db.session.commit()

        weighment_id = test_record.id

        owner_id = owner.id

    # Make the export request outside the application context.
    client = app.test_client()

    with client.session_transaction() as session:
        session["_user_id"] = str(owner_id)
        session["_fresh"] = True

    response = client.get(
        f"/platform/companies/{company_id}/export/zip"
    )

    print("ZIP HTTP:", response.status_code)

    assert response.status_code == 200
    assert is_zipfile(BytesIO(response.data))

    with ZipFile(BytesIO(response.data), "r") as archive:
        damaged = archive.testzip()

        assert damaged is None, (
            f"ZIP integrity failure: {damaged}"
        )

        expected_path = (
            f"vehicle_photos/{photo_filename}"
        )

        names = archive.namelist()

        print("Expected photo:", expected_path)
        print("Photo included:", expected_path in names)

        assert expected_path in names, (
            "Vehicle photo is missing from the ZIP."
        )

        exported_photo = archive.read(expected_path)

        assert exported_photo == expected_photo_bytes, (
            "Exported photo contents do not match the original."
        )

        print("Photo byte-for-byte verification: PASS")

    print("\nVEHICLE PHOTO EXPORT TEST PASSED.")

finally:
    # Remove only the temporary test records.
    if company_id is not None:
        with app.app_context():
            if weighment_id is not None:
                test_record = db.session.get(
                    Weighment,
                    weighment_id
                )

                if test_record:
                    db.session.delete(test_record)

            test_company = db.session.get(
                Company,
                company_id
            )

            if test_company:
                db.session.delete(test_company)

            db.session.commit()

        print("Temporary test records removed.")
