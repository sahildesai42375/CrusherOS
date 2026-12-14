
from app import app, db, Company, User

company_id = None

try:
    # Database setup happens inside this context only.
    with app.app_context():
        company = Company(
            name="TEMP SECURITY TEST",
            plant_type="Crusher Plant",
            status="paused"
        )

        db.session.add(company)
        db.session.commit()
        company_id = company.id

        platform_owner = User.query.filter_by(
            email="sahildesai42375@gmail.com"
        ).first()

        staff = User.query.filter(
            User.is_platform_owner.is_(False)
        ).first()

        active_company = Company.query.filter_by(
            status="active"
        ).first()

        platform_owner_id = (
            platform_owner.id if platform_owner else None
        )
        staff_id = staff.id if staff else None
        active_company_id = (
            active_company.id if active_company else None
        )

    # IMPORTANT: All client requests run OUTSIDE app.app_context().
    path = f"/platform/companies/{company_id}/export/pdf"

    if platform_owner_id is None:
        raise RuntimeError("Verified Platform Owner account not found.")

    # 1. Verified Platform Owner must be allowed.
    owner_client = app.test_client()

    with owner_client.session_transaction() as session:
        session["_user_id"] = str(platform_owner_id)
        session["_fresh"] = True

    response = owner_client.get(
        path,
        follow_redirects=False
    )

    print("Platform Owner HTTP:", response.status_code)
    assert response.status_code == 200, (
        "Platform Owner export failed."
    )
    print("Platform Owner access: PASS")

    # 2. Anonymous visitor must be blocked.
    public_client = app.test_client()

    response = public_client.get(
        path,
        follow_redirects=False
    )

    print("Anonymous HTTP:", response.status_code)
    print("Anonymous redirect:", response.headers.get("Location"))

    assert response.status_code == 302, (
        "FAIL: Anonymous visitor was not redirected."
    )
    print("Anonymous access blocked: PASS")

    # 3. Ordinary company user must be blocked.
    if staff_id is not None:
        staff_client = app.test_client()

        with staff_client.session_transaction() as session:
            session["_user_id"] = str(staff_id)
            session["_fresh"] = True

        response = staff_client.get(
            path,
            follow_redirects=False
        )

        print("Company user HTTP:", response.status_code)

        assert response.status_code in (302, 401, 403), (
            "FAIL: Company user may have accessed the export."
        )
        print("Company user access blocked: PASS")
    else:
        print("Company user test: SKIPPED (no company user found)")

    # 4. Active companies must not be exportable.
    if active_company_id is not None:
        response = owner_client.get(
            f"/platform/companies/{active_company_id}/export/pdf",
            follow_redirects=False
        )

        print("Active company HTTP:", response.status_code)

        assert response.status_code == 302, (
            "FAIL: Active company export was not blocked."
        )
        print("Active company export blocked: PASS")
    else:
        print("Active company test: SKIPPED (no active company found)")

    print("\nALL AVAILABLE SECURITY TESTS PASSED.")

finally:
    # Cleanup in a separate application context.
    if company_id is not None:
        with app.app_context():
            test_company = db.session.get(
                Company,
                company_id
            )

            if test_company:
                db.session.delete(test_company)
                db.session.commit()

        print("Temporary test company removed.")
