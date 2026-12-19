import os
import mimetypes
import boto3
from botocore.config import Config
from dotenv import load_dotenv

load_dotenv()
import uuid
import math
import hashlib
import requests
import re
import secrets
import zipfile
from datetime import datetime, timedelta
from werkzeug.utils import secure_filename
from werkzeug.middleware.proxy_fix import ProxyFix

from flask import (
    Flask, render_template, redirect, url_for,
    request, flash, jsonify, send_from_directory,
    send_file, abort
)
from io import BytesIO
from PIL import Image, UnidentifiedImageError
from openpyxl import Workbook
from openpyxl.styles import Font, PatternFill, Alignment, Border, Side
from openpyxl.utils import get_column_letter
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4, landscape
from reportlab.lib.styles import (
    getSampleStyleSheet,
    ParagraphStyle
)
from xml.sax.saxutils import escape
from reportlab.platypus import (
    SimpleDocTemplate,
    Table,
    TableStyle,
    Paragraph,
    Spacer
)
import qrcode
from qrcode.image.svg import SvgPathImage
from flask_sqlalchemy import SQLAlchemy
from sqlalchemy.exc import IntegrityError
from flask_migrate import Migrate
from flask_login import (
    LoginManager, UserMixin, login_user,
    logout_user, login_required, current_user
)
from flask_wtf.csrf import CSRFProtect
from werkzeug.security import (
    generate_password_hash, check_password_hash
)


# ==================================
# CONFIGURATION
# ==================================

app = Flask(__name__)
app.wsgi_app = ProxyFix(
    app.wsgi_app,
    x_for=1,
    x_proto=1
)


@app.context_processor
def inject_permissions():
    return {
        "has_permission": has_permission
    }



APP_ENV = os.environ.get(
    "CRUSHEROS_ENV",
    "development"
).strip().lower()

SECRET_KEY = os.environ.get("SECRET_KEY")

if not SECRET_KEY:
    if APP_ENV == "production":
        raise RuntimeError(
            "SECRET_KEY must be configured for production."
        )
    SECRET_KEY = "crusheros-development-key-change-before-production"

app.config["SECRET_KEY"] = SECRET_KEY

DATABASE_URL = os.environ.get(
    "DATABASE_URL",
    "sqlite:///crusheros.db"
)

if DATABASE_URL.startswith("postgres://"):
    DATABASE_URL = DATABASE_URL.replace(
        "postgres://",
        "postgresql+psycopg://",
        1
    )
elif DATABASE_URL.startswith("postgresql://"):
    DATABASE_URL = DATABASE_URL.replace(
        "postgresql://",
        "postgresql+psycopg://",
        1
    )

app.config["SQLALCHEMY_DATABASE_URI"] = DATABASE_URL
app.config["SQLALCHEMY_TRACK_MODIFICATIONS"] = False

app.config["SESSION_COOKIE_HTTPONLY"] = True
app.config["SESSION_COOKIE_SAMESITE"] = "Lax"
app.config["SESSION_COOKIE_SECURE"] = APP_ENV == "production"

app.config["MAX_CONTENT_LENGTH"] = 5 * 1024 * 1024
# ==================================
# WHATSAPP CLOUD API CONFIGURATION
# ==================================

WHATSAPP_ACCESS_TOKEN = os.environ.get(
    "WHATSAPP_ACCESS_TOKEN", ""
).strip()

WHATSAPP_PHONE_NUMBER_ID = os.environ.get(
    "WHATSAPP_PHONE_NUMBER_ID", ""
).strip()

WHATSAPP_API_VERSION = os.environ.get(
    "WHATSAPP_API_VERSION", "v27.0"
).strip()


def send_whatsapp_template(phone_number, template_name, components=None):

    if not WHATSAPP_ACCESS_TOKEN or not WHATSAPP_PHONE_NUMBER_ID:
        app.logger.warning(
            "WhatsApp is not configured. Message not sent."
        )
        return False

    url = (
        f"https://graph.facebook.com/"
        f"{WHATSAPP_API_VERSION}/"
        f"{WHATSAPP_PHONE_NUMBER_ID}/messages"
    )

    payload = {
        "messaging_product": "whatsapp",
        "to": phone_number,
        "type": "template",
        "template": {
            "name": template_name,
            "language": {"code": "en_US"}
        }
    }

    if components:
        payload["template"]["components"] = components

    headers = {
        "Authorization": f"Bearer {WHATSAPP_ACCESS_TOKEN}",
        "Content-Type": "application/json"
    }

    try:
        response = requests.post(
            url,
            headers=headers,
            json=payload,
            timeout=15
        )

        if response.ok:
            return True

        app.logger.error(
            "WhatsApp API returned status %s.",
            response.status_code
        )
        return False

    except requests.RequestException:
        app.logger.exception("WhatsApp message request failed.")
        return False


UPLOAD_FOLDER = os.path.join(app.root_path, "uploads")
os.makedirs(UPLOAD_FOLDER, exist_ok=True)

# Neon Object Storage settings. When these credentials are absent, the app
# keeps using local uploads (for the existing Oregon deployment).
NEON_STORAGE_BUCKET = os.environ.get(
    "NEON_STORAGE_BUCKET",
    "crusheros-vehicle-photos"
).strip()


def get_object_storage_client():
    storage_keys = (
        "AWS_ACCESS_KEY_ID",
        "AWS_SECRET_ACCESS_KEY",
        "AWS_ENDPOINT_URL_S3",
        "AWS_REGION"
    )
    storage_values = {
        key: os.environ.get(key, "").strip()
        for key in storage_keys
    }

    configured_values = [
        bool(value) for value in storage_values.values()
    ]

    if not any(configured_values):
        return None

    if not all(configured_values):
        missing = [
            key for key, value in storage_values.items()
            if not value
        ]
        raise RuntimeError(
            "Neon Object Storage configuration is incomplete: "
            + ", ".join(missing)
        )

    if not NEON_STORAGE_BUCKET:
        raise RuntimeError("NEON_STORAGE_BUCKET must not be empty.")

    return boto3.client(
        "s3",
        endpoint_url=storage_values["AWS_ENDPOINT_URL_S3"],
        aws_access_key_id=storage_values["AWS_ACCESS_KEY_ID"],
        aws_secret_access_key=storage_values["AWS_SECRET_ACCESS_KEY"],
        region_name=storage_values["AWS_REGION"],
        config=Config(s3={"addressing_style": "path"})
    )


ALLOWED_EXTENSIONS = {"jpg", "jpeg", "png", "webp"}

db = SQLAlchemy(app)
migrate = Migrate(app, db)

from sqlalchemy import event


def enable_sqlite_foreign_keys(dbapi_connection, connection_record):
    cursor = dbapi_connection.cursor()
    cursor.execute("PRAGMA foreign_keys=ON")
    cursor.close()


with app.app_context():
    if db.engine.dialect.name == "sqlite":
        event.listen(
            db.engine,
            "connect",
            enable_sqlite_foreign_keys

    )

csrf = CSRFProtect(app)

login_manager = LoginManager()
login_manager.init_app(app)
login_manager.login_view = "login"


# ==================================
# COMPANY MODEL
# ==================================

class Company(db.Model):
    id = db.Column(db.Integer, primary_key=True)

    name = db.Column(db.String(150), nullable=False)

    plant_type = db.Column(db.String(50), nullable=False)

    status = db.Column(
        db.String(20),
        nullable=False,
        default="active",
        server_default="active"
    )

    paused_at = db.Column(
        db.DateTime,
        nullable=True
    )

    deleted_at = db.Column(
        db.DateTime,
        nullable=True
    )

    deleted_by = db.Column(
    db.Integer,
    nullable=True
    )
    created_at = db.Column(
        db.DateTime,
        default=datetime.utcnow
    )

    users = db.relationship(
        "User",
        backref="company"
    )


# ==================================
# USER MODEL
# ==================================

# PHASE 18 — ROLE PERMISSIONS


ROLE_PERMISSIONS = {
    "owner": [
        "dashboard", "weighbridge", "vehicles",
        "inventory", "parties", "gate_exits",
        "deliveries", "billing", "expenses",
        "reports", "staff"
    ],
    "manager": [
        "dashboard", "weighbridge", "vehicles",
        "inventory", "parties", "gate_exits",
        "deliveries", "billing", "expenses",
        "reports"
    ],
    "operator": [
        "dashboard", "weighbridge", "vehicles",
        "gate_exits", "deliveries"
    ],
    "accountant": [
        "dashboard", "billing", "expenses",
        "parties", "reports"
    ]
}

ROLE_ACTION_PERMISSIONS = {
    "owner": [
        "expense_view",
        "expense_add",
        "expense_edit",
        "expense_delete"
    ],
    "manager": [
        "expense_view",
        "expense_add",
        "expense_edit"
    ],
    "accountant": [
        "expense_view",
        "expense_add"
    ],
    "operator": []
}


def has_permission(permission):
    if not current_user.is_authenticated:
        return False

    allowed = ROLE_PERMISSIONS.get(current_user.role, [])
    return permission in allowed


def has_action_permission(action):
    if not current_user.is_authenticated:
        return False

    allowed = ROLE_ACTION_PERMISSIONS.get(current_user.role, [])
    return action in allowed

@app.context_processor
def inject_permission_helpers():
    return {
        "has_permission": has_permission,
        "has_action_permission": has_action_permission
    }
class User(UserMixin, db.Model):
    id = db.Column(db.Integer, primary_key=True)
    full_name = db.Column(db.String(100), nullable=False)
    email = db.Column(db.String(150), unique=True, nullable=False)
    phone = db.Column(db.String(20), nullable=True)
    whatsapp_notifications = db.Column(
        db.Boolean,
        nullable=False,
        default=False,
        server_default=db.false()
    )
    password_hash = db.Column(db.String(255), nullable=False)

    role = db.Column(db.String(30), default="owner")
    is_platform_owner = db.Column(
        db.Boolean,
        nullable=False,
        default=False,
        server_default=db.false()
    )

    company_id = db.Column(
        db.Integer,
        db.ForeignKey("company.id"),
        nullable=False
    )

    def set_password(self, password):
        self.password_hash = generate_password_hash(password)

    def check_password(self, password):
        return check_password_hash(self.password_hash, password)


# ==================================
# PASSWORD RESET REQUEST MODEL
# ==================================

class PasswordResetRequest(db.Model):
    __tablename__ = "password_reset_request"

    id = db.Column(db.Integer, primary_key=True)

    user_id = db.Column(
        db.Integer,
        db.ForeignKey("user.id"),
        nullable=False
    )

    company_id = db.Column(
        db.Integer,
        db.ForeignKey("company.id"),
        nullable=False
    )

    status = db.Column(
        db.String(20),
        nullable=False,
        default="pending"
    )

    requested_at = db.Column(
        db.DateTime,
        nullable=False,
        default=datetime.utcnow
    )

    reviewed_at = db.Column(db.DateTime, nullable=True)

    reviewed_by = db.Column(
        db.Integer,
        db.ForeignKey("user.id"),
        nullable=True
    )

    token_hash = db.Column(db.String(64), nullable=True)

    token_expires_at = db.Column(db.DateTime, nullable=True)

    used_at = db.Column(db.DateTime, nullable=True)

    user = db.relationship(
        "User",
        foreign_keys=[user_id]
    )

    reviewer = db.relationship(
        "User",
        foreign_keys=[reviewed_by]
    )

    company = db.relationship("Company")

# ==================================
# WEIGHMENT MODEL
# ==================================

class Weighment(db.Model):
    id = db.Column(db.Integer, primary_key=True)

    company_id = db.Column(
        db.Integer,
        db.ForeignKey("company.id"),
        nullable=False,
        index=True
    )

    user_id = db.Column(
        db.Integer,
        db.ForeignKey("user.id"),
        nullable=False
    )

    vehicle_number = db.Column(
        db.String(30),
        nullable=False
    )

    vehicle_photo = db.Column(
        db.String(255),
        nullable=False
    )

    party_name = db.Column(
        db.String(150),
        nullable=False
    )

    material = db.Column(
        db.String(100),
        nullable=False
    )

    gross_weight = db.Column(
        db.Float,
        nullable=False
    )

    tare_weight = db.Column(
        db.Float,
        nullable=False
    )

    net_weight = db.Column(
        db.Float,
        nullable=False
    )

    created_at = db.Column(
        db.DateTime,
        default=datetime.utcnow,
        nullable=False
    )
    deleted_at = db.Column(
        db.DateTime,
        nullable=True
    )

    deleted_by = db.Column(
        db.Integer,
        nullable=True
    )

# ==================================
# GATE EXIT MODEL
# ==================================

class GateExit(db.Model):
    id = db.Column(db.Integer, primary_key=True)

    company_id = db.Column(
        db.Integer,
        db.ForeignKey("company.id"),
        nullable=False,
        index=True
    )

    weighment_id = db.Column(
        db.Integer,
        db.ForeignKey("weighment.id"),
        nullable=False,
        unique=True
    )

    user_id = db.Column(
        db.Integer,
        db.ForeignKey("user.id"),
        nullable=False
    )

    exited_at = db.Column(
        db.DateTime,
        default=datetime.utcnow,
        nullable=False
    )


# ==================================
# PHASE 14 — DELIVERY MODEL
# ==================================

class Delivery(db.Model):
    __tablename__ = "delivery"

    id = db.Column(db.Integer, primary_key=True)

    company_id = db.Column(
        db.Integer,
        db.ForeignKey("company.id"),
        nullable=False,
        index=True
    )

    weighment_id = db.Column(
        db.Integer,
        db.ForeignKey("weighment.id"),
        nullable=False,
        unique=True
    )

    user_id = db.Column(
        db.Integer,
        db.ForeignKey("user.id"),
        nullable=False
    )

    destination = db.Column(
        db.String(300),
        nullable=False
    )

    receiver_name = db.Column(
        db.String(100),
        nullable=False
    )

    receiver_phone = db.Column(
        db.String(20),
        nullable=False
    )

    otp_hash = db.Column(
        db.String(255),
        nullable=False
    )

    otp_expires_at = db.Column(
        db.DateTime,
        nullable=False
    )

    otp_attempts = db.Column(
        db.Integer,
        nullable=False,
        default=0
    )

    status = db.Column(
        db.String(30),
        nullable=False,
        default="In Transit"
    )

    verified_at = db.Column(db.DateTime)

    created_at = db.Column(
        db.DateTime,
        default=datetime.utcnow,
        nullable=False
    )

    weighment = db.relationship("Weighment")
    user = db.relationship("User")
    company = db.relationship("Company")


# ==================================
# BILLING MODEL
# ==================================

class Billing(db.Model):

    id = db.Column(db.Integer, primary_key=True)

    company_id = db.Column(
        db.Integer,
        db.ForeignKey("company.id"),
        nullable=False,
        index=True
    )

    weighment_id = db.Column(
        db.Integer,
        db.ForeignKey("weighment.id"),
        nullable=False,
        unique=True
    )

    invoice_number = db.Column(
        db.String(50),
        unique=True,
        nullable=False
    )

    challan_number = db.Column(
        db.String(50),
        unique=True,
        nullable=False
    )

    rate_per_tonne = db.Column(
        db.Float,
        nullable=False
    )

    subtotal = db.Column(
        db.Float,
        nullable=False
    )

    gst_percent = db.Column(
        db.Float,
        nullable=False,
        default=0
    )

    gst_amount = db.Column(
        db.Float,
        nullable=False
    )

    grand_total = db.Column(
        db.Float,
        nullable=False
    )

    created_at = db.Column(
        db.DateTime,
        default=datetime.utcnow,
        nullable=False
    )

    # PHASE 15 — PAYMENT TRACKING

    amount_paid = db.Column(
        db.Float,
        nullable=False,
        default=0
    )

    payment_status = db.Column(
        db.String(30),
        nullable=False,
        default="Unpaid"
    )


# PHASE 16 — PAYMENT HISTORY MODEL
class InvoicePayment(db.Model):
    id = db.Column(db.Integer, primary_key=True)

    company_id = db.Column(
        db.Integer,
        db.ForeignKey("company.id"),
        nullable=False,
        index=True
    )

    billing_id = db.Column(
        db.Integer,
        db.ForeignKey("billing.id"),
        nullable=False,
        index=True
    )

    user_id = db.Column(
        db.Integer,
        db.ForeignKey("user.id"),
        nullable=False
    )

    amount = db.Column(db.Float, nullable=False)

    payment_method = db.Column(
        db.String(50),
        nullable=False,
        default="Cash"
    )

    reference_number = db.Column(db.String(100))

    notes = db.Column(db.String(250))

    created_at = db.Column(
        db.DateTime,
        default=datetime.utcnow,
        nullable=False
    )


# PHASE 17 — EXPENSE MANAGEMENT MODEL
class Expense(db.Model):
    id = db.Column(db.Integer, primary_key=True)

    company_id = db.Column(
        db.Integer,
        db.ForeignKey("company.id"),
        nullable=False,
        index=True
    )

    user_id = db.Column(
        db.Integer,
        db.ForeignKey("user.id"),
        nullable=False
    )

    category = db.Column(
        db.String(50),
        nullable=False
    )

    description = db.Column(
        db.String(250),
        nullable=False
    )

    amount = db.Column(
        db.Float,
        nullable=False
    )

    payment_method = db.Column(
        db.String(50),
        nullable=False,
        default="Cash"
    )

    expense_date = db.Column(
        db.Date,
        nullable=False
    )

    created_at = db.Column(
        db.DateTime,
        default=datetime.utcnow,
        nullable=False
    )
    deleted_at = db.Column(
        db.DateTime,
        nullable=True
    )

    deleted_by = db.Column(
        db.Integer,
        nullable=True
    )


# ==================================
# VEHICLE MODEL
# ==================================

class Vehicle(db.Model):
    id = db.Column(db.Integer, primary_key=True)

    company_id = db.Column(
        db.Integer,
        db.ForeignKey("company.id"),
        nullable=False,
        index=True
    )

    vehicle_number = db.Column(
        db.String(30),
        nullable=False
    )

    vehicle_type = db.Column(
        db.String(50),
        nullable=False
    )

    owner_name = db.Column(
        db.String(100),
        nullable=False
    )

    phone = db.Column(db.String(20))

    created_at = db.Column(
        db.DateTime,
        default=datetime.utcnow,
        nullable=False
    )

    __table_args__ = (
        db.UniqueConstraint(
            "company_id",
            "vehicle_number",
            name="unique_company_vehicle"
        ),
    )


# ==================================
# INVENTORY MODELS
# ==================================

class InventoryMaterial(db.Model):
    __tablename__ = "inventory_material"

    id = db.Column(db.Integer, primary_key=True)

    company_id = db.Column(
        db.Integer,
        db.ForeignKey("company.id"),
        nullable=False,
        index=True
    )

    material_name = db.Column(db.String(100), nullable=False)
    opening_stock_mt = db.Column(db.Float, nullable=False, default=0)

    created_at = db.Column(
        db.DateTime,
        default=datetime.utcnow,
        nullable=False
    )

    __table_args__ = (
        db.UniqueConstraint(
            "company_id",
            "material_name",
            name="unique_company_material"
        ),
    )


class StockMovement(db.Model):
    __tablename__ = "stock_movement"

    id = db.Column(db.Integer, primary_key=True)

    company_id = db.Column(
        db.Integer,
        db.ForeignKey("company.id"),
        nullable=False,
        index=True
    )

    material_id = db.Column(
        db.Integer,
        db.ForeignKey("inventory_material.id"),
        nullable=False,
        index=True
    )

    user_id = db.Column(
        db.Integer,
        db.ForeignKey("user.id"),
        nullable=False
    )

    movement_type = db.Column(db.String(10), nullable=False)
    quantity_mt = db.Column(db.Float, nullable=False)
    notes = db.Column(db.String(250))

    created_at = db.Column(
        db.DateTime,
        default=datetime.utcnow,
        nullable=False
    )

    material = db.relationship("InventoryMaterial")
    user = db.relationship("User")


# ==================================
# PHASE 10 — INVENTORY STOCK SETTINGS
# ==================================

class InventoryStockSetting(db.Model):
    __tablename__ = "inventory_stock_setting"

    id = db.Column(db.Integer, primary_key=True)

    company_id = db.Column(
        db.Integer,
        db.ForeignKey("company.id"),
        nullable=False,
        index=True
    )

    material_id = db.Column(
        db.Integer,
        db.ForeignKey("inventory_material.id"),
        nullable=False,
        index=True
    )

    min_stock_mt = db.Column(
        db.Float,
        nullable=False,
        default=10.0
    )

    created_at = db.Column(
        db.DateTime,
        default=datetime.utcnow,
        nullable=False
    )

    material = db.relationship("InventoryMaterial")

    __table_args__ = (
        db.UniqueConstraint(
            "company_id",
            "material_id",
            name="unique_material_stock_setting"
        ),
    )


# ==================================
# PHASE 29 — NOTIFICATION MODEL
# ==================================

class Notification(db.Model):
    __tablename__ = "notification"

    id = db.Column(db.Integer, primary_key=True)

    company_id = db.Column(
        db.Integer,
        db.ForeignKey("company.id"),
        nullable=False,
        index=True
    )

    material_id = db.Column(
        db.Integer,
        db.ForeignKey("inventory_material.id"),
        nullable=False,
        index=True
    )

    notification_type = db.Column(
        db.String(50),
        nullable=False,
        default="low_stock"
    )

    title = db.Column(
        db.String(150),
        nullable=False
    )

    message = db.Column(
        db.String(300),
        nullable=False
    )

    is_read = db.Column(
        db.Boolean,
        nullable=False,
        default=False
    )

    created_at = db.Column(
        db.DateTime,
        default=datetime.utcnow,
        nullable=False
    )

    resolved_at = db.Column(
        db.DateTime,
        nullable=True
    )

    material = db.relationship("InventoryMaterial")

    __table_args__ = (
        db.UniqueConstraint(
            "company_id",
            "material_id",
            "notification_type",
            name="unique_company_material_notification"
        ),
    )

# ==================================
# PARTY & CUSTOMER MODELS
# ==================================

class Party(db.Model):
    __tablename__ = "party"

    id = db.Column(db.Integer, primary_key=True)
    company_id = db.Column(
        db.Integer, db.ForeignKey("company.id"),
        nullable=False, index=True
    )
    name = db.Column(db.String(150), nullable=False)
    phone = db.Column(db.String(20))
    address = db.Column(db.String(300))
    gst_number = db.Column(db.String(20))
    credit_limit = db.Column(db.Float, nullable=False, default=0)
    opening_balance = db.Column(db.Float, nullable=False, default=0)
    created_at = db.Column(db.DateTime, default=datetime.utcnow, nullable=False)

    __table_args__ = (
        db.UniqueConstraint("company_id", "name", name="unique_company_party"),
    )


class PartyPayment(db.Model):
    __tablename__ = "party_payment"

    id = db.Column(db.Integer, primary_key=True)
    company_id = db.Column(
        db.Integer, db.ForeignKey("company.id"),
        nullable=False, index=True
    )
    party_id = db.Column(
        db.Integer, db.ForeignKey("party.id"),
        nullable=False, index=True
    )
    user_id = db.Column(db.Integer, db.ForeignKey("user.id"), nullable=False)
    amount = db.Column(db.Float, nullable=False)
    notes = db.Column(db.String(250))
    created_at = db.Column(
        db.DateTime,
        default=datetime.utcnow,
        nullable=False
    )

    party = db.relationship("Party", backref="payments")
    user = db.relationship("User")


# ==================================
# LOGIN MANAGER
# ==================================

@login_manager.user_loader
def load_user(user_id):
    try:
        user_id = int(user_id)
    except (TypeError, ValueError):
        return None

    return db.session.get(User, user_id)

# ==========================================
# COMPANY ACCOUNT ACCESS PROTECTION
# ==========================================

@app.before_request
def enforce_company_account_status():

    if not current_user.is_authenticated:
        return None

    # Never lock out the verified Platform Owner.
    if (
        current_user.is_platform_owner
        and current_user.email.strip().lower()
        == "sahildesai42375@gmail.com"
    ):
        return None

    company = db.session.get(
        Company,
        current_user.company_id
    )

    if (
        company is None
        or company.status != "active"
        or company.deleted_at is not None
    ):
        logout_user()

        flash(
            "Your company account is paused or unavailable. Please contact the CrusherOS Platform Owner.",
            "error"
        )

        return redirect(url_for("login"))

    return None
# ==================================
# FILE VALIDATION
# ==================================

def allowed_file(filename):
    return (
        bool(filename)
        and "." in filename
        and filename.rsplit(".", 1)[1].lower() in ALLOWED_EXTENSIONS
    )


def verify_image_file(file_storage):
    try:
        file_storage.stream.seek(0)

        with Image.open(file_storage.stream) as image:
            if image.format not in ("JPEG", "PNG", "WEBP"):
                return False

            image.verify()

        file_storage.stream.seek(0)
        return True

    except (UnidentifiedImageError, OSError, ValueError):
        return False

    finally:
        file_storage.stream.seek(0)


# ==================================
# HOME
# ==================================

@app.route("/")
def index():
    if current_user.is_authenticated:
        return redirect(url_for("dashboard"))

    return redirect(url_for("login"))




# ==================================
# COMPANY REGISTRATION
# PUBLIC REGISTRATION DISABLED
# ==================================

@app.route("/register", methods=["GET", "POST"])
def register():

    # Redirect already logged-in users
    if current_user.is_authenticated:
        return redirect(url_for("dashboard"))

    # Public company registration is disabled
    flash(
        "Public registration is disabled. Please contact the CrusherOS Platform Administrator.",
        "error"
    )

    return redirect(url_for("login"))


# ==================================
# LOGIN
# ==================================

# ==================================
# LOGIN
# ==================================

@app.route("/login", methods=["GET", "POST"])
def login():

    if current_user.is_authenticated:
        return redirect(url_for("dashboard"))

    if request.method == "POST":

        email = request.form.get("email", "").strip().lower()
        password = request.form.get("password", "")

        user = db.session.scalar(
            db.select(User).filter_by(email=email)
        )

        if user and user.check_password(password):

            is_platform_owner = (
                user.is_platform_owner
                and user.email.strip().lower()
                == "sahildesai42375@gmail.com"
            )

            if not is_platform_owner:
                company = db.session.get(
                    Company,
                    user.company_id
                )

                if (
                    company is None
                    or company.status != "active"
                    or company.deleted_at is not None
                ):
                    flash(
                        "Your company account is paused or unavailable. Please contact the CrusherOS Platform Owner.",
                        "error"
                    )
                    return render_template("login.html")

            login_user(user)
            return redirect(url_for("dashboard"))

        flash("Invalid email or password.", "error")

    return render_template("login.html")

# ==================================
# PHASE 9 — DASHBOARD UPGRADE
# ==================================


# ==================================
# PHASE 29 — NOTIFICATIONS PAGE
# ==================================

@app.route("/notifications")
@login_required
def notifications():

    if not has_permission("inventory"):
        flash(
            "You do not have permission to access Notifications.",
            "error"
        )
        return redirect(url_for("dashboard"))

    status = request.args.get("status", "all")

    query = Notification.query.filter_by(
        company_id=current_user.company_id
    )

    if status == "active":
        query = query.filter(
            Notification.resolved_at.is_(None)
        )

    elif status == "resolved":
        query = query.filter(
            Notification.resolved_at.isnot(None)
        )

    notification_records = query.order_by(
        Notification.created_at.desc()
    ).all()

    active_count = Notification.query.filter_by(
        company_id=current_user.company_id
    ).filter(
        Notification.resolved_at.is_(None)
    ).count()

    unread_count = Notification.query.filter_by(
        company_id=current_user.company_id,
        is_read=False
    ).filter(
        Notification.resolved_at.is_(None)
    ).count()

    resolved_count = Notification.query.filter_by(
        company_id=current_user.company_id
    ).filter(
        Notification.resolved_at.isnot(None)
    ).count()

    return render_template(
        "notifications.html",
        notifications=notification_records,
        status=status,
        active_count=active_count,
        unread_count=unread_count,
        resolved_count=resolved_count
    )

# ==================================
# PHASE 29 — MARK NOTIFICATION READ
# ==================================

@app.route("/notifications/<int:notification_id>/read", methods=["POST"])
@login_required
def mark_notification_read(notification_id):

    if not has_permission("inventory"):
        flash("You do not have permission to manage notifications.", "error")
        return redirect(url_for("dashboard"))

    notification = Notification.query.filter_by(
        id=notification_id,
        company_id=current_user.company_id
    ).first_or_404()

    notification.is_read = True
    db.session.commit()

    flash("Notification marked as read.", "success")

    return redirect(
        url_for(
            "notifications",
            status=request.args.get("status", "all")
        )
    )

# ==================================
# PHASE 29 — MARK ALL NOTIFICATIONS READ
# ==================================

@app.route("/notifications/read-all", methods=["POST"])
@login_required
def mark_all_notifications_read():

    if not has_permission("inventory"):
        flash("You do not have permission to manage notifications.", "error")
        return redirect(url_for("dashboard"))

    Notification.query.filter_by(
        company_id=current_user.company_id,
        is_read=False
    ).filter(
        Notification.resolved_at.is_(None)
    ).update(
        {"is_read": True},
        synchronize_session=False
    )

    db.session.commit()

    flash("All active notifications marked as read.", "success")

    return redirect(url_for("notifications"))


@app.route("/dashboard")
@login_required
def dashboard():
    if not has_permission("dashboard"):
        flash("You do not have permission to access this page.", "error")
        return redirect(url_for("login"))

    today = datetime.now().date()
    company_id = current_user.company_id

    # Today's weighment trips
            # Today's active weighment trips
    trips = Weighment.query.filter(
        Weighment.company_id == company_id,
        db.func.date(Weighment.created_at) == today,
        Weighment.deleted_at.is_(None)
    ).all()
    total_trips = len(trips)
    total_weight = sum(item.net_weight for item in trips)

    # Today's invoice sales
    today_bills = Billing.query.filter(
        Billing.company_id == company_id,
        db.func.date(Billing.created_at) == today
    ).all()

    today_sales = round(
        sum(bill.grand_total for bill in today_bills), 2
    )

    # Today's payment collections
    today_party_payments = PartyPayment.query.filter(
        PartyPayment.company_id == company_id,
        db.func.date(PartyPayment.created_at) == today
    ).all()

    today_invoice_payments = InvoicePayment.query.filter(
        InvoicePayment.company_id == company_id,
        db.func.date(InvoicePayment.created_at) == today
    ).all()

    today_collections = round(
        sum(item.amount for item in today_party_payments)
        + sum(item.amount for item in today_invoice_payments),
        2
    )

    # All-time outstanding balance
    company_parties = Party.query.filter_by(
        company_id=company_id
    ).all()

    total_outstanding = 0.0

    for party in company_parties:
        financials = get_party_financials(party)
        total_outstanding += financials["outstanding"]

    total_outstanding = round(total_outstanding, 2)

    # Phase 20 — Business Performance
    all_bills = Billing.query.filter_by(
        company_id=company_id
    ).all()

    total_revenue = round(
        sum(bill.grand_total for bill in all_bills), 2
    )

    all_expenses = Expense.query.filter_by(
        company_id=company_id
    ).filter(
        Expense.deleted_at.is_(None)
    ).all()

    total_expenses = round(
        sum(expense.amount for expense in all_expenses), 2
    )

    estimated_net_profit = round(
        total_revenue - total_expenses, 2
    )

    # Inventory and low-stock calculations
    materials = InventoryMaterial.query.filter_by(
        company_id=company_id
    ).order_by(
        InventoryMaterial.material_name.asc()
    ).all()

    stock_settings = InventoryStockSetting.query.filter_by(
        company_id=company_id
    ).all()

    settings_by_material = {
        setting.material_id: setting.min_stock_mt
        for setting in stock_settings
    }

    stock_rows = []
    low_stock_rows = []
    total_stock = 0.0

    DEFAULT_LOW_STOCK_THRESHOLD = 10.0
    notification_changes = False

    for material in materials:
        movements = StockMovement.query.filter_by(
            company_id=company_id,
            material_id=material.id
        ).all()

        stock_in = sum(
            item.quantity_mt for item in movements
            if item.movement_type == "in"
        )

        stock_out = sum(
            item.quantity_mt for item in movements
            if item.movement_type == "out"
        )

        available_stock = round(
            material.opening_stock_mt + stock_in - stock_out,
            2
        )

        total_stock += available_stock

        min_stock_mt = settings_by_material.get(
            material.id,
            DEFAULT_LOW_STOCK_THRESHOLD
        )

        is_low_stock = available_stock <= min_stock_mt

        row = {
            "material": material,
            "available_stock": available_stock,
            "min_stock_mt": min_stock_mt,
            "is_low_stock": is_low_stock
        }

        stock_rows.append(row)

        if is_low_stock:
            low_stock_rows.append(row)

        # Phase 29 — Notification Synchronization
        notification = Notification.query.filter_by(
            company_id=company_id,
            material_id=material.id,
            notification_type="low_stock"
        ).first()

        if is_low_stock:

            notification_title = (
                "Low Stock Alert: " + material.material_name
            )

            notification_message = (
                f"{material.material_name} has only "
                f"{available_stock:.2f} MT available. "
                f"Minimum required stock is "
                f"{min_stock_mt:.2f} MT."
            )

            if notification is None:
                notification = Notification(
                    company_id=company_id,
                    material_id=material.id,
                    notification_type="low_stock",
                    title=notification_title,
                    message=notification_message,
                    is_read=False,
                    created_at=datetime.utcnow()
                )

                db.session.add(notification)
                notification_changes = True

            elif notification.resolved_at is not None:
                # Reopen a previously resolved notification
                notification.title = notification_title
                notification.message = notification_message
                notification.is_read = False
                notification.resolved_at = None
                notification.created_at = datetime.utcnow()

                notification_changes = True

            else:
                # Refresh the active notification message
                if (
                    notification.title != notification_title
                    or notification.message != notification_message
                ):
                    notification.title = notification_title
                    notification.message = notification_message
                    notification_changes = True

        else:
            # Resolve the notification when stock is replenished
            if (
                notification is not None
                and notification.resolved_at is None
            ):
                notification.resolved_at = datetime.utcnow()
                notification_changes = True

    # Save notification changes once
    if notification_changes:
        db.session.commit()
    # Active unread notification count
    notification_count = Notification.query.filter_by(
        company_id=company_id,
        notification_type="low_stock",
        is_read=False,
        resolved_at=None
    ).count()

       # Phase 13 - Gate Exit Statistics

    total_exited_vehicles = (
        db.session.query(GateExit)
        .join(
            Weighment,
            GateExit.weighment_id == Weighment.id
        )
        .filter(
            GateExit.company_id == company_id,
            Weighment.deleted_at.is_(None)
        )
        .count()
    )

    total_weighments = Weighment.query.filter_by(
        company_id=company_id
    ).filter(
        Weighment.deleted_at.is_(None)
    ).count()

    pending_gate_exits = max(
        0,
        total_weighments - total_exited_vehicles
    )

    # Phase 21 - Recent Activity
    recent_weighments = Weighment.query.filter_by(
        company_id=company_id
    ).filter(
        Weighment.deleted_at.is_(None)
    ).order_by(
        Weighment.id.desc()
    ).limit(5).all()

    recent_bills = Billing.query.filter_by(
        company_id=company_id
    ).order_by(
        Billing.id.desc()
    ).limit(5).all()

    recent_expenses = Expense.query.filter_by(
        company_id=company_id
    ).filter(
        Expense.deleted_at.is_(None)
    ).order_by(
        Expense.id.desc()
    ).limit(5).all()

    return render_template(
        "dashboard.html",
        company=current_user.company,
        total_trips=total_trips,
        total_weight=total_weight,
        today_sales=today_sales,
        today_collections=today_collections,
        total_outstanding=total_outstanding,
        total_stock=round(total_stock, 2),
        stock_rows=stock_rows,
        low_stock_rows=low_stock_rows,
        low_stock_threshold=DEFAULT_LOW_STOCK_THRESHOLD,
        pending_gate_exits=pending_gate_exits,
        total_exited_vehicles=total_exited_vehicles,

        # Phase 20
        total_revenue=total_revenue,
        total_expenses=total_expenses,
        estimated_net_profit=estimated_net_profit,

        # Phase 21
        recent_weighments=recent_weighments,
        recent_bills=recent_bills,
        recent_expenses=recent_expenses,

        # Phase 29
        notification_count=notification_count
    )

# ==================================
# PHASE 11 — SMART WEIGHBRIDGE
# ==================================

@app.route("/weighbridge", methods=["GET", "POST"])
@login_required
def weighbridge():
    if not has_permission("weighbridge"):
        flash("You do not have permission to access Weighbridge.", "error")
        return redirect(url_for("dashboard"))

    if request.method == "POST":

        vehicle_number = request.form.get(
            "vehicle_number", ""
        ).strip().upper()

        party_name = request.form.get(
            "party_name", ""
        ).strip()

        material_name = request.form.get(
            "material", ""
        ).strip()

        photo = request.files.get("vehicle_photo")

        # Validate weight values
        try:
            gross_weight = float(
                request.form.get("gross_weight", "")
            )
            tare_weight = float(
                request.form.get("tare_weight", "")
            )
        except (ValueError, TypeError):
            flash("Please enter valid weight values.", "error")
            return redirect(url_for("weighbridge"))

        if not math.isfinite(gross_weight) or not math.isfinite(tare_weight):
            flash("Weight values must be valid numbers.", "error")
            return redirect(url_for("weighbridge"))

        if gross_weight <= 0 or tare_weight < 0:
            flash("Enter valid positive weight values.", "error")
            return redirect(url_for("weighbridge"))

        if gross_weight <= tare_weight:
            flash("Gross weight must be greater than tare weight.", "error")
            return redirect(url_for("weighbridge"))

        if not vehicle_number or not party_name or not material_name:
            flash("Please select vehicle, party and material.", "error")
            return redirect(url_for("weighbridge"))

        # Confirm vehicle belongs to this company
        vehicle = Vehicle.query.filter(
            Vehicle.company_id == current_user.company_id,
            db.func.upper(Vehicle.vehicle_number) == vehicle_number
        ).first()

        if not vehicle:
            flash("Please select a registered vehicle.", "error")
            return redirect(url_for("weighbridge"))

        # Confirm party belongs to this company
        party = Party.query.filter(
            Party.company_id == current_user.company_id,
            db.func.lower(Party.name) == party_name.lower()
        ).first()

        if not party:
            flash("Please select a registered customer / party.", "error")
            return redirect(url_for("weighbridge"))

        # Confirm material belongs to this company
        material = InventoryMaterial.query.filter(
            InventoryMaterial.company_id == current_user.company_id,
            db.func.lower(InventoryMaterial.material_name) == material_name.lower()
        ).first()

        if not material:
            flash("Please select a registered inventory material.", "error")
            return redirect(url_for("weighbridge"))

        # Validate vehicle photo
        if not photo or not photo.filename:
            flash("Please upload a vehicle photo.", "error")
            return redirect(url_for("weighbridge"))

        if not allowed_file(photo.filename):
            flash("Only JPG, JPEG, PNG and WEBP photos are allowed.", "error")
            return redirect(url_for("weighbridge"))

        if not verify_image_file(photo):
            flash("The uploaded file is not a valid JPG, PNG or WEBP image.", "error")

            return redirect(url_for("weighbridge"))
        safe_original_name = secure_filename(photo.filename)

        if "." not in safe_original_name:
            flash("Invalid photo filename.", "error")
            return redirect(url_for("weighbridge"))

        extension = safe_original_name.rsplit(".", 1)[1].lower()
        filename = f"{uuid.uuid4().hex}.{extension}"
        net_weight = round(gross_weight - tare_weight, 2)

        photo_storage = None
        photo_object_key = None
        photo_path = None
        photo_reference = filename

        # Save the photo to private Neon Object Storage when configured.
        # Otherwise retain local storage for the existing deployment.
        try:
            photo_storage = get_object_storage_client()

            if photo_storage:
                photo_object_key = (
                    f"companies/{current_user.company_id}/"
                    f"vehicle_photos/{filename}"
                )

                photo.stream.seek(0)
                photo_storage.upload_fileobj(
                    photo.stream,
                    NEON_STORAGE_BUCKET,
                    photo_object_key,
                    ExtraArgs={
                        "ContentType": (
                            mimetypes.guess_type(filename)[0]
                            or "application/octet-stream"
                        )
                    }
                )
                photo.stream.seek(0)
                photo_reference = photo_object_key

            else:
                photo_path = os.path.join(
                    UPLOAD_FOLDER,
                    filename
                )
                photo.save(photo_path)

            record = Weighment(
                company_id=current_user.company_id,
                user_id=current_user.id,
                vehicle_number=vehicle.vehicle_number,
                vehicle_photo=photo_reference,
                party_name=party.name,
                material=material.material_name,
                gross_weight=gross_weight,
                tare_weight=tare_weight,
                net_weight=net_weight
            )

            db.session.add(record)
            db.session.commit()

            flash(
                f"Weighment #{record.id} saved successfully!",
                "success"
            )

        except Exception:
            db.session.rollback()

            if photo_storage and photo_object_key:
                try:
                    photo_storage.delete_object(
                        Bucket=NEON_STORAGE_BUCKET,
                        Key=photo_object_key
                    )
                except Exception:
                    app.logger.exception(
                        "Could not remove failed object-storage upload"
                    )

            if photo_path and os.path.exists(photo_path):
                try:
                    os.remove(photo_path)
                except OSError:
                    app.logger.exception("Could not remove failed upload")

            app.logger.exception("Weighment save failed")
            flash("Weighment could not be saved. Please try again.", "error")

        return redirect(url_for("weighbridge"))

    # Load company-specific dropdown data
    vehicles = Vehicle.query.filter_by(
        company_id=current_user.company_id
    ).order_by(
        Vehicle.vehicle_number.asc()
    ).all()

    parties = Party.query.filter_by(
        company_id=current_user.company_id
    ).order_by(
        Party.name.asc()
    ).all()

    materials = InventoryMaterial.query.filter_by(
        company_id=current_user.company_id
    ).order_by(
        InventoryMaterial.material_name.asc()
    ).all()

    # Recent weighment records
    records = Weighment.query.filter_by(
       company_id=current_user.company_id
    ).filter(
        Weighment.deleted_at.is_(None)
    ).order_by(
        Weighment.created_at.desc()
    ).limit(100).all()

    return render_template(
        "weighbridge.html",
        records=records,
        vehicles=vehicles,
        parties=parties,
        materials=materials,
        company=current_user.company
    )


# ==================================
# DIGITAL WEIGHMENT SLIP
# ==================================

@app.route("/weighment/<int:record_id>/slip")
@login_required
def weighment_slip(record_id):
    if not has_permission("weighbridge"):
        flash("You do not have permission to access Weighment Slips.", "error")
        return redirect(url_for("dashboard"))

    record = Weighment.query.filter_by(
        id=record_id,
        company_id=current_user.company_id
    ).first_or_404()

    return render_template(
        "weighment_slip.html",
        record=record,
        company=current_user.company
    )



# ==================================
# AUTOMATIC DIGITAL GATE PASS
# ==================================

@app.route("/gate-pass/<int:record_id>")
@login_required
def gate_pass(record_id):
    if not has_permission("gate_exits"):
        flash("You do not have permission to access Gate Pass.", "error")
        return redirect(url_for("dashboard"))

    record = Weighment.query.filter_by(
        id=record_id,
        company_id=current_user.company_id
    ).first_or_404()

    pass_number = f"GP-{record.id:06d}"

    verify_url = url_for(
        "gate_pass_verify",
        record_id=record.id,
        _external=True
    )

    return render_template(
        "gate_pass.html",
        record=record,
        company=current_user.company,
        pass_number=pass_number,
        verify_url=verify_url
    )


# ==================================
# GATE PASS QR CODE
# ==================================

@app.route("/gate-pass/<int:record_id>/qr.svg")
@login_required
def gate_pass_qr(record_id):
    if not has_permission("gate_exits"):
        flash("You do not have permission to access Gate Pass.", "error")
        return redirect(url_for("dashboard"))

    record = Weighment.query.filter_by(
        id=record_id,
        company_id=current_user.company_id
    ).first_or_404()

    verify_url = url_for(
        "gate_pass_verify",
        record_id=record.id,
        _external=True
    )

    qr = qrcode.QRCode(
        version=1,
        box_size=8,
        border=4
    )

    qr.add_data(verify_url)
    qr.make(fit=True)

    image = qr.make_image(image_factory=SvgPathImage)

    output = BytesIO()
    image.save(output)
    output.seek(0)

    return send_file(
        output,
        mimetype="image/svg+xml",
        download_name=f"gate-pass-{record.id}.svg"
    )


# ==================================
# GATE PASS VERIFICATION
# ==================================

@app.route("/gate-pass/<int:record_id>/verify")
@login_required
def gate_pass_verify(record_id):
    if not has_permission("gate_exits"):
        flash("You do not have permission to verify Gate Passes.", "error")
        return redirect(url_for("dashboard"))

    record = Weighment.query.filter_by(
        id=record_id,
        company_id=current_user.company_id
    ).first_or_404()

    exit_record = GateExit.query.filter_by(
        weighment_id=record.id,
        company_id=current_user.company_id
    ).first()

    return render_template(
        "gate_pass_verify.html",
        record=record,
        company=current_user.company,
        pass_number=f"GP-{record.id:06d}",
        exit_record=exit_record
    )


# ==================================
# AUTHORIZE VEHICLE GATE EXIT
# ==================================

@app.route("/gate-exit/<int:record_id>", methods=["POST"])
@login_required
def authorize_gate_exit(record_id):
    if not has_permission("gate_exits"):
        flash("You do not have permission to authorize Gate Exits.", "error")
        return redirect(url_for("dashboard"))

    record = Weighment.query.filter_by(
        id=record_id,
        company_id=current_user.company_id
    ).first_or_404()

    existing_exit = GateExit.query.filter_by(
        weighment_id=record.id,
        company_id=current_user.company_id
    ).first()

    if existing_exit:
        flash("This vehicle has already been marked EXITED.", "warning")
        return redirect(url_for("gate_pass_verify", record_id=record.id))

    try:
        exit_record = GateExit(
            company_id=current_user.company_id,
            weighment_id=record.id,
            user_id=current_user.id
        )

        db.session.add(exit_record)
        db.session.commit()

        flash("Vehicle successfully marked as EXITED.", "success")

    except Exception:
        db.session.rollback()
        app.logger.exception("Gate exit authorization failed.")

        existing_exit = GateExit.query.filter_by(
            weighment_id=record.id,
            company_id=current_user.company_id
        ).first()

        if existing_exit:
            flash("This vehicle has already been marked EXITED.", "warning")
        else:
            flash("Gate exit could not be recorded. Please try again.", "error")

    return redirect(url_for("gate_pass_verify", record_id=record.id))


# ==================================
# PHASE 13 — GATE EXIT HISTORY
# ==================================

@app.route("/gate-exits")
@login_required
def gate_exits():
    if not has_permission("gate_exits"):
        flash("You do not have permission to access Gate Exit Management.", "error")
        return redirect(url_for("dashboard"))
    company_id = current_user.company_id
    search = request.args.get("search", "").strip().upper()

    all_records = Weighment.query.filter_by(
        company_id=company_id
    ).filter(
        Weighment.deleted_at.is_(None)
    ).order_by(
        Weighment.created_at.desc()
    ).all()

    exit_records = GateExit.query.filter_by(
        company_id=company_id
    ).order_by(GateExit.exited_at.desc()).all()

    pending_records = [
        record for record in all_records
        if not GateExit.query.filter_by(
            weighment_id=record.id,
            company_id=company_id
        ).first()
    ]

    if search:
        pending_records = [
            record for record in pending_records
            if search in (record.vehicle_number or "").upper()
            or search in (record.party_name or "").upper()
            or search in (record.material or "").upper()
        ]
    exit_rows = []

    for exit_record in exit_records:

        record = Weighment.query.filter_by(
            id=exit_record.weighment_id,
            company_id=company_id
        ).filter(
            Weighment.deleted_at.is_(None)
        ).first()

        if record and (
            not search
            or search in (record.vehicle_number or "").upper()
            or search in (record.party_name or "").upper()
            or search in (record.material or "").upper()
        ):
            exit_rows.append({
                "exit": exit_record,
                "record": record
            })

    return render_template(
        "gate_exits.html",
        pending_records=pending_records,
        exit_rows=exit_rows,
        search=search
    )


# ==================================
# INVOICE AND DELIVERY CHALLAN
# ==================================


@app.route("/billing/<int:billing_id>")
@login_required
def billing_document(billing_id):

    if not has_permission("billing"):
        flash("You do not have permission to access Billing Documents.", "error")
        return redirect(url_for("dashboard"))

    bill = Billing.query.filter_by(
        id=billing_id,
        company_id=current_user.company_id
    ).filter(
        Weighment.deleted_at.is_(None)
    ).first_or_404()

    weighment = Weighment.query.filter_by(
        id=bill.weighment_id,
        company_id=current_user.company_id
    ).first_or_404()

    return render_template(
        "billing_document.html",
        bill=bill,
        weighment=weighment,
        company=current_user.company
    )


# ==================================
# VEHICLE MANAGEMENT
# ==================================

@app.route("/vehicles", methods=["GET", "POST"])
@login_required
def vehicles():
    if not has_permission("vehicles"):
        flash("You do not have permission to access Vehicles.", "error")
        return redirect(url_for("dashboard"))
    if request.method == "POST":

        vehicle_number = request.form.get(
            "vehicle_number", ""
        ).strip().upper()

        vehicle_type = request.form.get(
            "vehicle_type", ""
        ).strip()

        owner_name = request.form.get(
            "owner_name", ""
        ).strip()

        phone = request.form.get(
            "phone", ""
        ).strip()

        if not all([vehicle_number, vehicle_type, owner_name]):
            flash("Please fill in all required fields.", "error")
            return redirect(url_for("vehicles"))

        if len(vehicle_number) > 30:
            flash("Vehicle number is too long.", "error")
            return redirect(url_for("vehicles"))

        if len(owner_name) > 100 or len(phone) > 20:
            flash("Some details are too long.", "error")
            return redirect(url_for("vehicles"))

        existing = Vehicle.query.filter_by(
            company_id=current_user.company_id,
            vehicle_number=vehicle_number
        ).first()

        if existing:
            flash("This vehicle is already registered.", "error")
            return redirect(url_for("vehicles"))

        vehicle = Vehicle(
            company_id=current_user.company_id,
            vehicle_number=vehicle_number,
            vehicle_type=vehicle_type,
            owner_name=owner_name,
            phone=phone or None
        )

        try:
            db.session.add(vehicle)
            db.session.commit()
            flash("Vehicle registered successfully!", "success")

        except Exception:
            db.session.rollback()
            app.logger.exception("Vehicle registration failed")
            flash("Vehicle could not be registered.", "error")

        return redirect(url_for("vehicles"))

    search = request.args.get("search", "").strip()

    query = Vehicle.query.filter_by(
        company_id=current_user.company_id
    )

    if search:
        query = query.filter(
            Vehicle.vehicle_number.ilike(f"%{search}%")
        )

    vehicle_list = query.order_by(
        Vehicle.created_at.desc()
    ).all()

    return render_template(
        "vehicles.html",
        company=current_user.company,
        vehicles=vehicle_list,
        search=search
    )

@app.route("/vehicles/<int:vehicle_id>")
@login_required
def vehicle_detail(vehicle_id):

    if not has_permission("vehicles"):
        flash("You do not have permission to access Vehicle Details.", "error")
        return redirect(url_for("dashboard"))

    vehicle = Vehicle.query.filter_by(
        id=vehicle_id,
        company_id=current_user.company_id
    ).first_or_404()

    history = Weighment.query.filter_by(
        company_id=current_user.company_id,
        vehicle_number=vehicle.vehicle_number
    ).filter(
        Weighment.deleted_at.is_(None)
    ).order_by(
        Weighment.created_at.desc()
    ).all()

    total_trips = len(history)

    total_net_weight = sum(
        record.net_weight for record in history
    )

    total_tonnes = total_net_weight / 1000

    last_visit = history[0].created_at if history else None

    return render_template(
        "vehicle_detail.html",
        company=current_user.company,
        vehicle=vehicle,
        history=history,
        total_trips=total_trips,
        total_net_weight=total_net_weight,
        total_tonnes=total_tonnes,
        last_visit=last_visit
    )

# ==================================
# PHASE 10 — ADVANCED INVENTORY
# ==================================

@app.route("/inventory", methods=["GET", "POST"])
@login_required
def inventory():
    if not has_permission("inventory"):
        flash("You do not have permission to access Inventory.", "error")
        return redirect(url_for("dashboard"))

    if request.method == "POST":

        action = request.form.get("action", "").strip()

        # ADD MATERIAL
        if action == "add_material":

            material_name = request.form.get(
                "material_name", ""
            ).strip()

            try:
                opening_stock = float(
                    request.form.get("opening_stock_mt", "0")
                )
            except (ValueError, TypeError):
                flash("Enter a valid opening stock quantity.", "error")
                return redirect(url_for("inventory"))

            if not material_name or len(material_name) > 100:
                flash("Enter a valid material name.", "error")
                return redirect(url_for("inventory"))

            if not math.isfinite(opening_stock) or opening_stock < 0:
                flash("Opening stock must be zero or more.", "error")
                return redirect(url_for("inventory"))

            existing = InventoryMaterial.query.filter(
                InventoryMaterial.company_id == current_user.company_id,
                db.func.lower(InventoryMaterial.material_name) == material_name.lower()
            ).first()

            if existing:
                flash("This material is already registered.", "error")
                return redirect(url_for("inventory"))

            material = InventoryMaterial(
                company_id=current_user.company_id,
                material_name=material_name,
                opening_stock_mt=opening_stock
            )

            try:
                db.session.add(material)
                db.session.commit()
                flash("Material added successfully!", "success")
            except Exception:
                db.session.rollback()
                app.logger.exception("Material creation failed")
                flash("Material could not be added.", "error")

            return redirect(url_for("inventory"))

        # RECORD STOCK MOVEMENT
        if action == "stock_movement":

            try:
                material_id = int(request.form.get("material_id", ""))
                quantity = float(request.form.get("quantity_mt", ""))
            except (ValueError, TypeError):
                flash("Select a material and enter a valid quantity.", "error")
                return redirect(url_for("inventory"))

            movement_type = request.form.get(
                "movement_type", ""
            ).strip().lower()

            notes = request.form.get("notes", "").strip()

            if movement_type not in ("in", "out"):
                flash("Choose Stock In or Stock Out.", "error")
                return redirect(url_for("inventory"))

            if not math.isfinite(quantity) or quantity <= 0:
                flash("Quantity must be greater than zero.", "error")
                return redirect(url_for("inventory"))

            if len(notes) > 250:
                flash("Notes must be 250 characters or fewer.", "error")
                return redirect(url_for("inventory"))

            material = InventoryMaterial.query.filter_by(
                id=material_id,
                company_id=current_user.company_id
            ).first()

            if not material:
                flash("Material not found.", "error")
                return redirect(url_for("inventory"))

            movements = StockMovement.query.filter_by(
                company_id=current_user.company_id,
                material_id=material.id
            ).all()

            current_stock = material.opening_stock_mt

            for movement in movements:
                if movement.movement_type == "in":
                    current_stock += movement.quantity_mt
                else:
                    current_stock -= movement.quantity_mt

            if movement_type == "out" and quantity > current_stock:
                flash(
                    f"Insufficient stock. Available: {current_stock:.2f} MT.",
                    "error"
                )
                return redirect(url_for("inventory"))

            movement = StockMovement(
                company_id=current_user.company_id,
                material_id=material.id,
                user_id=current_user.id,
                movement_type=movement_type,
                quantity_mt=quantity,
                notes=notes or None
            )

            try:
                db.session.add(movement)
                db.session.commit()
                flash("Stock movement saved successfully!", "success")
            except Exception:
                db.session.rollback()
                app.logger.exception("Stock movement save failed")
                flash("Stock movement could not be saved.", "error")

            return redirect(url_for("inventory"))

        flash("Invalid inventory action.", "error")
        return redirect(url_for("inventory"))

    # LOAD MATERIALS
    materials = InventoryMaterial.query.filter_by(
        company_id=current_user.company_id
    ).order_by(
        InventoryMaterial.material_name.asc()
    ).all()

    stock_rows = []
    total_stock = 0.0

    # CALCULATE STOCK AND MINIMUM LEVEL
    for material in materials:

        movements = StockMovement.query.filter_by(
            company_id=current_user.company_id,
            material_id=material.id
        ).all()

        stock_in = sum(
            item.quantity_mt for item in movements
            if item.movement_type == "in"
        )

        stock_out = sum(
            item.quantity_mt for item in movements
            if item.movement_type == "out"
        )

        available_stock = (
            material.opening_stock_mt + stock_in - stock_out
        )

        # Find saved minimum stock setting
        setting = InventoryStockSetting.query.filter_by(
            company_id=current_user.company_id,
            material_id=material.id
        ).first()

        # Default minimum stock = 10 MT
        min_stock_mt = setting.min_stock_mt if setting else 10.0

        is_low_stock = available_stock <= min_stock_mt


        total_stock += available_stock

        stock_rows.append({
            "material": material,
            "stock_in": round(stock_in, 2),
            "stock_out": round(stock_out, 2),
            "available_stock": round(available_stock, 2),
            "min_stock_mt": round(min_stock_mt, 2),
            "is_low_stock": is_low_stock
        })


    # RECENT MOVEMENT HISTORY
    recent_movements = StockMovement.query.filter_by(
        company_id=current_user.company_id
    ).order_by(
        StockMovement.created_at.desc()
    ).limit(50).all()

    return render_template(
        "inventory.html",
        company=current_user.company,
        stock_rows=stock_rows,
        materials=materials,
        recent_movements=recent_movements,
        total_stock=round(total_stock, 2)
    )


# ==================================
# PHASE 10 — SAVE MINIMUM STOCK
# ==================================

@app.route("/inventory/history")
@login_required
def inventory_history():
    if not has_permission("inventory"):
        flash("You do not have permission to access inventory.", "error")
        return redirect(url_for("dashboard"))

    query = StockMovement.query.filter_by(
        company_id=current_user.company_id
    )

    search = request.args.get("search", "").strip()
    movement_type = request.args.get("movement_type", "").strip()
    start_date = request.args.get("start_date", "").strip()
    end_date = request.args.get("end_date", "").strip()

    if search:
        query = query.join(InventoryMaterial).filter(
            InventoryMaterial.material_name.ilike(f"%{search}%")
        )

    if movement_type in ["in", "out"]:
        query = query.filter(
            StockMovement.movement_type == movement_type
        )

    if start_date:
        try:
            start = datetime.strptime(start_date, "%Y-%m-%d")
            query = query.filter(StockMovement.created_at >= start)
        except ValueError:
            flash("Invalid start date.", "error")

    if end_date:
        try:
            end = datetime.strptime(end_date, "%Y-%m-%d") + timedelta(days=1)
            query = query.filter(StockMovement.created_at < end)
        except ValueError:
            flash("Invalid end date.", "error")

    movements = query.order_by(
        StockMovement.created_at.desc()
    ).all()

    total_in = sum(
        item.quantity_mt for item in movements
        if item.movement_type == "in"
    )

    total_out = sum(
        item.quantity_mt for item in movements
        if item.movement_type == "out"
    )

    return render_template(
        "inventory_history.html",
        movements=movements,
        search=search,
        movement_type=movement_type,
        start_date=start_date,
        end_date=end_date,
        total_in=round(total_in, 2),
        total_out=round(total_out, 2)
    )


# ==================================
# PHASE 26 — INVENTORY PDF EXPORT
# ==================================

@app.route("/inventory/history/pdf")
@login_required
def inventory_history_pdf():

    if not has_permission("inventory"):
        flash("You do not have permission to export inventory.", "error")
        return redirect(url_for("dashboard"))

    query = StockMovement.query.filter_by(
        company_id=current_user.company_id
    )

    search = request.args.get("search", "").strip()
    movement_type = request.args.get("movement_type", "").strip()
    start_date = request.args.get("start_date", "").strip()
    end_date = request.args.get("end_date", "").strip()

    if search:
        query = query.join(InventoryMaterial).filter(
            InventoryMaterial.material_name.ilike(f"%{search}%")
        )

    if movement_type in ("in", "out"):
        query = query.filter(
            StockMovement.movement_type == movement_type
        )

    if start_date:
        try:
            start = datetime.strptime(start_date, "%Y-%m-%d")
            query = query.filter(
                StockMovement.created_at >= start
            )
        except ValueError:
            flash("Invalid start date.", "error")
            return redirect(url_for("inventory_history"))

    if end_date:
        try:
            end = datetime.strptime(
                end_date, "%Y-%m-%d"
            ) + timedelta(days=1)

            query = query.filter(
                StockMovement.created_at < end
            )
        except ValueError:
            flash("Invalid end date.", "error")
            return redirect(url_for("inventory_history"))

    movements = query.order_by(
        StockMovement.created_at.desc()
    ).all()

    total_in = sum(
        item.quantity_mt for item in movements
        if item.movement_type == "in"
    )

    total_out = sum(
        item.quantity_mt for item in movements
        if item.movement_type == "out"
    )

    buffer = BytesIO()

    document = SimpleDocTemplate(
        buffer,
        pagesize=landscape(A4),
        rightMargin=25,
        leftMargin=25,
        topMargin=30,
        bottomMargin=30
    )

    styles = getSampleStyleSheet()
    elements = []

    elements.append(
        Paragraph(
            "CrusherOS - Inventory Report",
            styles["Title"]
        )
    )

    elements.append(Spacer(1, 12))

    elements.append(
        Paragraph(
            f"Company: {current_user.company.name}",
            styles["Normal"]
        )
    )

    elements.append(
        Paragraph(
            f"Generated: {datetime.now().strftime('%d-%m-%Y %I:%M %p')}",
            styles["Normal"]
        )
    )

    elements.append(Spacer(1, 15))

    elements.append(
        Paragraph(
            f"Total Stock In: {total_in:.2f} MT"
            f" &nbsp;&nbsp;&nbsp; "
            f"Total Stock Out: {total_out:.2f} MT"
            f" &nbsp;&nbsp;&nbsp; "
            f"Net Movement: {total_in - total_out:.2f} MT",
            styles["Normal"]
        )
    )

    elements.append(Spacer(1, 15))

    table_data = [[
        "Date",
        "Material",
        "Movement",
        "Quantity (MT)",
        "Recorded By",
        "Notes"
    ]]

    for item in movements:
        table_data.append([
            item.created_at.strftime("%d-%m-%Y %H:%M"),
            item.material.material_name,
            item.movement_type.upper(),
            f"{item.quantity_mt:.2f}",
            item.user.full_name if item.user else "-",
            item.notes or "-"
        ])

    report_table = Table(
        table_data,
        repeatRows=1,
        colWidths=[95, 125, 75, 85, 110, 180]
    )

    report_table.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#1b222b")),
        ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
        ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
        ("FONTSIZE", (0, 0), (-1, -1), 8),
        ("GRID", (0, 0), (-1, -1), 0.5, colors.grey),
        ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
        ("ROWBACKGROUNDS", (0, 1), (-1, -1), [
            colors.white,
            colors.HexColor("#edf2f7")
        ]),
        ("TOPPADDING", (0, 0), (-1, -1), 7),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 7)
    ]))

    elements.append(report_table)

    document.build(elements)

    buffer.seek(0)

    return send_file(
        buffer,
        mimetype="application/pdf",
        as_attachment=True,
        download_name="CrusherOS_Inventory_Report.pdf"
    )

@app.route(
    "/inventory/<int:material_id>/settings",
    methods=["POST"]
)
@login_required
def inventory_stock_setting(material_id):
    if not has_permission("inventory"):
        flash("You do not have permission to manage inventory settings.", "error")
        return redirect(url_for("dashboard"))

    material = InventoryMaterial.query.filter_by(
        id=material_id,
        company_id=current_user.company_id
    ).first_or_404()

    try:
        min_stock = float(
            request.form.get("min_stock_mt", "")
        )
    except (ValueError, TypeError):
        flash("Enter a valid minimum stock level.", "error")
        return redirect(url_for("inventory"))

    if not math.isfinite(min_stock) or min_stock < 0:
        flash("Minimum stock cannot be negative.", "error")
        return redirect(url_for("inventory"))

    setting = InventoryStockSetting.query.filter_by(
        company_id=current_user.company_id,
        material_id=material.id
    ).first()

    try:

        if setting:
            setting.min_stock_mt = min_stock

        else:
            setting = InventoryStockSetting(
                company_id=current_user.company_id,
                material_id=material.id,
                min_stock_mt=min_stock
            )
            db.session.add(setting)

        db.session.commit()

        flash(
            f"Minimum stock updated for {material.material_name}.",
            "success"
        )

    except Exception:
        db.session.rollback()
        app.logger.exception("Minimum stock update failed")
        flash("Minimum stock could not be updated.", "error")

    return redirect(url_for("inventory"))


# ==================================
# PHASE 27 — INVENTORY EXCEL EXPORT
# ==================================

@app.route("/inventory/history/excel")
@login_required
def inventory_history_excel():

    if not has_permission("inventory"):
        flash("You do not have permission to export inventory.", "error")
        return redirect(url_for("dashboard"))

    query = StockMovement.query.filter_by(
        company_id=current_user.company_id
    )

    search = request.args.get("search", "").strip()
    movement_type = request.args.get("movement_type", "").strip()
    start_date = request.args.get("start_date", "").strip()
    end_date = request.args.get("end_date", "").strip()

    if search:
        query = query.join(InventoryMaterial).filter(
            InventoryMaterial.material_name.ilike(f"%{search}%")
        )

    if movement_type in ("in", "out"):
        query = query.filter(
            StockMovement.movement_type == movement_type
        )

    if start_date:
        try:
            start = datetime.strptime(start_date, "%Y-%m-%d")
            query = query.filter(
                StockMovement.created_at >= start
            )
        except ValueError:
            flash("Invalid start date.", "error")
            return redirect(url_for("inventory_history"))

    if end_date:
        try:
            end = datetime.strptime(
                end_date, "%Y-%m-%d"
            ) + timedelta(days=1)

            query = query.filter(
                StockMovement.created_at < end
            )
        except ValueError:
            flash("Invalid end date.", "error")
            return redirect(url_for("inventory_history"))

    movements = query.order_by(
        StockMovement.created_at.desc()
    ).all()

    total_in = sum(
        item.quantity_mt for item in movements
        if item.movement_type == "in"
    )

    total_out = sum(
        item.quantity_mt for item in movements
        if item.movement_type == "out"
    )

    workbook = Workbook()
    sheet = workbook.active
    sheet.title = "Inventory History"

    sheet.merge_cells("A1:F1")
    sheet["A1"] = "CrusherOS - Inventory Report"
    sheet["A1"].font = Font(
        bold=True, size=16, color="FFFFFF"
    )
    sheet["A1"].fill = PatternFill(
        "solid", fgColor="1B222B"
    )
    sheet["A1"].alignment = Alignment(horizontal="center")

    sheet["A3"] = "Company"
    sheet["B3"] = current_user.company.name

    sheet["A4"] = "Generated"
    sheet["B4"] = datetime.now().strftime(
        "%d-%m-%Y %I:%M %p"
    )

    sheet["A6"] = "Total Stock In (MT)"
    sheet["B6"] = round(total_in, 2)

    sheet["C6"] = "Total Stock Out (MT)"
    sheet["D6"] = round(total_out, 2)

    sheet["E6"] = "Net Movement (MT)"
    sheet["F6"] = round(total_in - total_out, 2)

    headers = [
        "Date & Time",
        "Material",
        "Movement",
        "Quantity (MT)",
        "Recorded By",
        "Notes"
    ]

    header_row = 8

    for col_num, heading in enumerate(headers, 1):
        cell = sheet.cell(
            row=header_row,
            column=col_num,
            value=heading
        )
        cell.font = Font(bold=True, color="FFFFFF")
        cell.fill = PatternFill(
            "solid", fgColor="1B222B"
        )
        cell.alignment = Alignment(horizontal="center")

    for row_num, item in enumerate(movements, header_row + 1):
        values = [
            item.created_at.strftime("%d-%m-%Y %H:%M"),
            item.material.material_name,
            item.movement_type.upper(),
            round(item.quantity_mt, 2),
            item.user.full_name if item.user else "-",
            item.notes or "-"
        ]

        for col_num, value in enumerate(values, 1):
            cell = sheet.cell(
                row=row_num,
                column=col_num,
                value=value
            )
            cell.alignment = Alignment(
                vertical="center",
                wrap_text=True
            )

            if col_num == 3:
                color = (
                    "008000"
                    if item.movement_type == "in"
                    else "CC0000"
                )
                cell.font = Font(bold=True, color=color)

    column_widths = [22, 25, 16, 18, 22, 35]

    for index, width in enumerate(column_widths, 1):
        sheet.column_dimensions[
            get_column_letter(index)
        ].width = width

    sheet.freeze_panes = "A9"
    sheet.auto_filter.ref = (
        f"A8:F{header_row + len(movements)}"
    )

    buffer = BytesIO()
    workbook.save(buffer)
    buffer.seek(0)

    return send_file(
        buffer,
        mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        as_attachment=True,
        download_name="CrusherOS_Inventory_Report.xlsx"
    )

# ==================================
# PARTY & CUSTOMER MANAGEMENT
# ==================================

def get_party_financials(party):
    weighments = Weighment.query.filter_by(
        company_id=current_user.company_id,
        party_name=party.name
    ).all()

    weighment_ids = [item.id for item in weighments]
    bills = []

    if weighment_ids:
        bills = Billing.query.filter(
            Billing.company_id == current_user.company_id,
            Billing.weighment_id.in_(weighment_ids)
        ).order_by(Billing.created_at.desc()).all()

    bill_ids = [bill.id for bill in bills]

    payments = PartyPayment.query.filter_by(
        company_id=current_user.company_id,
        party_id=party.id
    ).order_by(PartyPayment.created_at.desc()).all()

    invoice_payments = []

    if bill_ids:
        invoice_payments = InvoicePayment.query.filter(
            InvoicePayment.company_id == current_user.company_id,
            InvoicePayment.billing_id.in_(bill_ids)
        ).order_by(InvoicePayment.created_at.desc()).all()

    billed_total = round(
        sum(item.grand_total for item in bills), 2
    )

    paid_total = round(
        sum(item.amount for item in payments)
        + sum(item.amount for item in invoice_payments), 2
    )

    outstanding = round(
        party.opening_balance + billed_total - paid_total, 2
    )

    return {
        "weighments": weighments,
        "bills": bills,
        "payments": payments,
        "invoice_payments": invoice_payments,
        "billed_total": billed_total,
        "paid_total": paid_total,
        "outstanding": outstanding
    }


@app.route("/parties", methods=["GET", "POST"])
@login_required
def parties():
    if not has_permission("parties"):
        flash("You do not have permission to access Party Management.", "error")
        return redirect(url_for("dashboard"))
    if request.method == "POST":
        name = request.form.get("name", "").strip()
        phone = request.form.get("phone", "").strip()
        address = request.form.get("address", "").strip()
        gst_number = request.form.get("gst_number", "").strip().upper()
        try:
            credit_limit = float(request.form.get("credit_limit", "0"))
            opening_balance = float(request.form.get("opening_balance", "0"))
        except (ValueError, TypeError):
            flash("Enter valid credit limit and opening balance.", "error")
            return redirect(url_for("parties"))

        if not name:
            flash("Customer / party name is required.", "error")
            return redirect(url_for("parties"))
        if len(name) > 150 or len(phone) > 20 or len(address) > 300 or len(gst_number) > 20:
            flash("One or more customer details are too long.", "error")
            return redirect(url_for("parties"))
        if not math.isfinite(credit_limit) or not math.isfinite(opening_balance) or credit_limit < 0:
            flash("Credit limit must be zero or more and amounts must be valid.", "error")
            return redirect(url_for("parties"))

        existing = Party.query.filter(
            Party.company_id == current_user.company_id,
            db.func.lower(Party.name) == name.lower()
        ).first()
        if existing:
            flash("A party with this name already exists.", "error")
            return redirect(url_for("parties"))

        party = Party(
            company_id=current_user.company_id,
            name=name,
            phone=phone or None,
            address=address or None,
            gst_number=gst_number or None,
            credit_limit=credit_limit,
            opening_balance=opening_balance
        )
        try:
            db.session.add(party)
            db.session.commit()
            flash("Customer / party added successfully.", "success")
        except Exception:
            db.session.rollback()
            app.logger.exception("Party creation failed")
            flash("Customer could not be saved.", "error")
        return redirect(url_for("parties"))

    party_rows = []
    all_parties = Party.query.filter_by(
        company_id=current_user.company_id
    ).order_by(Party.name.asc()).all()

    total_outstanding = 0
    for party in all_parties:
        financials = get_party_financials(party)
        total_outstanding += financials["outstanding"]
        party_rows.append({
            "party": party,
            "outstanding": financials["outstanding"],
            "billed_total": financials["billed_total"],
            "paid_total": financials["paid_total"]
        })

    return render_template(
        "parties.html",
        company=current_user.company,
        party_rows=party_rows,
        total_parties=len(all_parties),
        total_outstanding=round(total_outstanding, 2)
    )


@app.route("/parties/<int:party_id>")
@login_required
def party_detail(party_id):
    if not has_permission("parties"):
        flash("You do not have permission to access Party Management.", "error")
        return redirect(url_for("dashboard"))
    party = Party.query.filter_by(
        id=party_id,
        company_id=current_user.company_id
    ).first_or_404()
    financials = get_party_financials(party)
    return render_template(
        "party_detail.html",
        company=current_user.company,
        party=party,
        **financials
    )


@app.route("/parties/<int:party_id>/payment", methods=["POST"])
@login_required
def party_payment(party_id):
    if not has_permission("parties"):
        flash("You do not have permission to manage Party Payments.", "error")
        return redirect(url_for("dashboard"))
    party = Party.query.filter_by(
        id=party_id,
        company_id=current_user.company_id
    ).first_or_404()

    try:
        amount = float(request.form.get("amount", ""))
    except (ValueError, TypeError):
        flash("Enter a valid payment amount.", "error")
        return redirect(url_for("party_detail", party_id=party.id))

    notes = request.form.get("notes", "").strip()
    if not math.isfinite(amount) or amount <= 0:
        flash("Payment amount must be greater than zero.", "error")
        return redirect(url_for("party_detail", party_id=party.id))
    if len(notes) > 250:
        flash("Payment notes must be 250 characters or fewer.", "error")
        return redirect(url_for("party_detail", party_id=party.id))

    payment = PartyPayment(
        company_id=current_user.company_id,
        party_id=party.id,
        user_id=current_user.id,
        amount=amount,
        notes=notes or None
    )
    try:
        db.session.add(payment)
        db.session.commit()
        flash("Payment entry saved.", "success")
    except Exception:
        db.session.rollback()
        app.logger.exception("Party payment save failed")
        flash("Payment could not be saved.", "error")
    return redirect(url_for("party_detail", party_id=party.id))


# PHASE 8 ROUTE — REPORTS

@app.route("/reports")
@login_required
def reports():
    if not has_permission("reports"):
        flash("You do not have permission to access Reports.", "error")
        return redirect(url_for("dashboard"))

    # Default report period: current calendar month.
    today = datetime.now().date()
    default_start = today.replace(day=1).strftime("%Y-%m-%d")
    default_end = today.strftime("%Y-%m-%d")

    start_raw = request.args.get("start_date", default_start).strip()
    end_raw = request.args.get("end_date", default_end).strip()

    # Validate dates strictly before using them in database filters.
    try:
        start_date = datetime.strptime(start_raw, "%Y-%m-%d").date()
        end_date = datetime.strptime(end_raw, "%Y-%m-%d").date()
    except ValueError:
        flash("Please select valid start and end dates.", "error")
        return redirect(url_for("reports"))

    if start_date > end_date:
        flash("Start date cannot be later than end date.", "error")
        return redirect(url_for("reports"))

    # Get company weighments for selected dates.
    weighments = Weighment.query.filter(
        Weighment.company_id == current_user.company_id,
        db.func.date(Weighment.created_at) >= start_raw,
        db.func.date(Weighment.created_at) <= end_raw
    ).order_by(Weighment.created_at.desc()).all()

    # Get company bills for selected dates.
    bills = Billing.query.filter(
        Billing.company_id == current_user.company_id,
        db.func.date(Billing.created_at) >= start_raw,
        db.func.date(Billing.created_at) <= end_raw
    ).order_by(Billing.created_at.desc()).all()


    # Get company party payments for selected dates.
    payments = PartyPayment.query.filter(
        PartyPayment.company_id == current_user.company_id,
        db.func.date(PartyPayment.created_at) >= start_raw,
        db.func.date(PartyPayment.created_at) <= end_raw
    ).order_by(PartyPayment.created_at.desc()).all()

    # Get company invoice payments for selected dates.
    invoice_payments = InvoicePayment.query.filter(
        InvoicePayment.company_id == current_user.company_id,
        db.func.date(InvoicePayment.created_at) >= start_raw,
        db.func.date(InvoicePayment.created_at) <= end_raw
    ).order_by(InvoicePayment.created_at.desc()).all()

    total_trips = len(weighments)
    total_weight_kg = sum(item.net_weight for item in weighments)
    total_weight_mt = total_weight_kg / 1000

    total_invoices = len(bills)
    total_subtotal = round(sum(item.subtotal for item in bills), 2)
    total_gst = round(sum(item.gst_amount for item in bills), 2)
    total_sales = round(sum(item.grand_total for item in bills), 2)

    total_payments = round(
        sum(item.amount for item in payments)
        + sum(item.amount for item in invoice_payments),
        2
    )

    # Daily activity combines weighments and invoices by their own transaction dates.
    daily_map = {}

    def get_daily_row(day_key):
        if day_key not in daily_map:
            daily_map[day_key] = {
                "day": day_key,
                "trips": 0,
                "weight_mt": 0.0,
                "invoices": 0,
                "sales": 0.0,
                "gst": 0.0,
                "payments": 0.0
            }
        return daily_map[day_key]

    for item in weighments:
        day_key = item.created_at.strftime("%Y-%m-%d")
        row = get_daily_row(day_key)
        row["trips"] += 1
        row["weight_mt"] += item.net_weight / 1000

    for item in bills:
        day_key = item.created_at.strftime("%Y-%m-%d")
        row = get_daily_row(day_key)
        row["invoices"] += 1
        row["sales"] += item.grand_total
        row["gst"] += item.gst_amount

    for item in payments:
        day_key = item.created_at.strftime("%Y-%m-%d")
        row = get_daily_row(day_key)
        row["payments"] += item.amount
    for item in invoice_payments:
        day_key = item.created_at.strftime("%Y-%m-%d")
        row = get_daily_row(day_key)
        row["payments"] += item.amount

    daily_rows = sorted(daily_map.values(), key=lambda row: row["day"], reverse=True)
    for row in daily_rows:
        row["weight_mt"] = round(row["weight_mt"], 3)
        row["sales"] = round(row["sales"], 2)
        row["gst"] = round(row["gst"], 2)
        row["payments"] = round(row["payments"], 2)

    # Monthly totals are grouped by invoice creation month within the selected period.
    monthly_map = {}
    for item in bills:
        month_key = item.created_at.strftime("%Y-%m")
        if month_key not in monthly_map:
            monthly_map[month_key] = {
                "month": month_key,
                "invoices": 0,
                "subtotal": 0.0,
                "gst": 0.0,
                "sales": 0.0
            }
        monthly_map[month_key]["invoices"] += 1
        monthly_map[month_key]["subtotal"] += item.subtotal
        monthly_map[month_key]["gst"] += item.gst_amount
        monthly_map[month_key]["sales"] += item.grand_total

    monthly_rows = sorted(monthly_map.values(), key=lambda row: row["month"], reverse=True)
    for row in monthly_rows:
        row["subtotal"] = round(row["subtotal"], 2)
        row["gst"] = round(row["gst"], 2)
        row["sales"] = round(row["sales"], 2)

    # Material weight processed in the selected period.
    material_map = {}
    for item in weighments:
        material_map[item.material] = material_map.get(item.material, 0.0) + item.net_weight
    material_rows = [
        {"name": name, "weight_mt": round(weight / 1000, 3)}
        for name, weight in sorted(material_map.items(), key=lambda pair: pair[0].lower())
    ]

    # Current outstanding is an all-time balance, not limited to the selected dates.
    party_rows = []
    parties_list = Party.query.filter_by(
        company_id=current_user.company_id
    ).order_by(Party.name.asc()).all()

    current_total_outstanding = 0.0
    for party in parties_list:
        financials = get_party_financials(party)
        current_total_outstanding += financials["outstanding"]
        party_rows.append({
            "party": party,
            "billed_total": financials["billed_total"],
            "paid_total": financials["paid_total"],
            "outstanding": financials["outstanding"]
        })

    party_rows.sort(key=lambda row: row["outstanding"], reverse=True)

    return render_template(
        "reports.html",
        company=current_user.company,
        start_date=start_raw,
        end_date=end_raw,
        total_trips=total_trips,
        total_weight_mt=round(total_weight_mt, 3),
        total_invoices=total_invoices,
        total_subtotal=total_subtotal,
        total_gst=total_gst,
        total_sales=total_sales,
        total_payments=total_payments,
        daily_rows=daily_rows,
        monthly_rows=monthly_rows,
        material_rows=material_rows,
        party_rows=party_rows,
        current_total_outstanding=round(current_total_outstanding, 2)
    )


# ==================================
# PROTECTED VEHICLE PHOTO
# ==================================

@app.route("/uploads/<path:filename>")
@login_required
def uploaded_file(filename):

    # Resolve the database record first. This keeps photo access scoped to
    # the authenticated user's company, including private object-storage keys.
    record = Weighment.query.filter_by(
        vehicle_photo=filename,
        company_id=current_user.company_id
    ).first_or_404()

    if "/" in record.vehicle_photo:
        storage = get_object_storage_client()

        if not storage:
            app.logger.error(
                "Object storage is not configured for photo record %s.",
                record.id
            )
            abort(503)

        try:
            stored_object = storage.get_object(
                Bucket=NEON_STORAGE_BUCKET,
                Key=record.vehicle_photo
            )
            photo_bytes = stored_object["Body"].read()

            return send_file(
                BytesIO(photo_bytes),
                mimetype=(
                    stored_object.get("ContentType")
                    or mimetypes.guess_type(record.vehicle_photo)[0]
                    or "application/octet-stream"
                ),
                download_name=os.path.basename(record.vehicle_photo),
                max_age=0
            )

        except Exception:
            app.logger.exception(
                "Private vehicle photo retrieval failed for record %s.",
                record.id
            )
            abort(404)

    # Legacy local filenames are accepted only as simple file names.
    local_filename = os.path.basename(record.vehicle_photo)

    if not local_filename or local_filename != record.vehicle_photo:
        abort(404)

    return send_from_directory(
        UPLOAD_FOLDER,
        local_filename,
        max_age=0
    )


# ==================================
# LOGOUT
# ==================================

@app.route("/logout", methods=["POST"])
@login_required
def logout():

    logout_user()
    flash("Logged out successfully.", "success")

    return redirect(url_for("login"))


# ==================================
# HEALTH
# ==================================

@app.route("/health")
def health():

    return jsonify({
        "status": "online",
        "application": "CrusherOS",
        "version": "1.1"
    })


# ==================================
# DELIVERY MANAGEMENT
# ==================================

@app.route("/deliveries")
@login_required
def deliveries():

    if not has_permission("deliveries"):
        flash(
            "You do not have permission to access Deliveries.",
            "error"
        )
        return redirect(url_for("dashboard"))

    delivery_records = Delivery.query.filter_by(
        company_id=current_user.company_id
    ).order_by(
        Delivery.created_at.desc()
    ).all()

    return render_template(
        "deliveries.html",
        deliveries=delivery_records,
        company=current_user.company
    )


# ==================================
# PHASE 14 — CREATE DELIVERY
# ==================================

@app.route(
    "/deliveries/create/<int:weighment_id>",
    methods=["GET", "POST"]
)
@login_required
def create_delivery(weighment_id):

    if not has_permission("deliveries"):
        flash(
            "You do not have permission to create deliveries.",
            "error"
        )
        return redirect(url_for("dashboard"))

        record = Weighment.query.filter_by(
        id=weighment_id,
        company_id=current_user.company_id
    ).filter(
        Weighment.deleted_at.is_(None)
    ).first_or_404()

    existing_delivery = Delivery.query.filter_by(
        weighment_id=record.id,
        company_id=current_user.company_id
    ).first()

    if existing_delivery:
        flash(
            "A delivery already exists for this weighbridge slip.",
            "warning"
        )
        return redirect(url_for("deliveries"))

    if request.method == "POST":

        destination = request.form.get(
            "destination", ""
        ).strip()

        receiver_name = request.form.get(
            "receiver_name", ""
        ).strip()

        receiver_phone = request.form.get(
            "receiver_phone", ""
        ).strip()

        if not destination or not receiver_name or not receiver_phone:
            flash(
                "Please fill in all delivery details.",
                "danger"
            )
            return render_template(
                "delivery_create.html",
                record=record
            )
        receiver_phone = re.sub(r"\D", "", receiver_phone)

        if not re.fullmatch(r"[6-9]\d{9}", receiver_phone):
            flash(
                "Enter a valid 10-digit Indian mobile number.",
                "danger"
            )
            return render_template(
                "delivery_create.html",
                record=record
            )

        receiver_phone = "+91" + receiver_phone



        otp = str(secrets.randbelow(900000) + 100000)

        delivery = Delivery(
            company_id=current_user.company_id,
            weighment_id=record.id,
            user_id=current_user.id,
            destination=destination,
            receiver_name=receiver_name,
            receiver_phone=receiver_phone,
            otp_hash=generate_password_hash(otp),
            otp_expires_at=datetime.utcnow() + timedelta(minutes=30),
            status="In Transit"
        )

        try:
            db.session.add(delivery)
            db.session.commit()

        except Exception:
            db.session.rollback()
            app.logger.exception("Delivery creation failed")
            flash(
                "Delivery could not be created.",
                "error"
            )
            return redirect(url_for("deliveries"))

        return render_template(
            "delivery_otp_created.html",
            delivery=delivery,
            record=record,
            otp=otp
        )

    return render_template(
        "delivery_create.html",
        record=record
    )


# ==================================
# PHASE 14 — VERIFY DELIVERY OTP
# ==================================

@app.route(
    "/deliveries/<int:delivery_id>/verify",
    methods=["GET", "POST"]
)
@login_required
def verify_delivery(delivery_id):

    if not has_permission("deliveries"):
        flash(
            "You do not have permission to verify deliveries.",
            "error"
        )
        return redirect(url_for("dashboard"))

    delivery = Delivery.query.filter_by(
        id=delivery_id,
        company_id=current_user.company_id
    ).first_or_404()

    record = Weighment.query.filter_by(
        id=delivery.weighment_id,
        company_id=current_user.company_id
    ).first_or_404()

    if delivery.status == "Delivered":
        flash(
            "This delivery is already confirmed.",
            "info"
        )
        return redirect(url_for("deliveries"))

    if request.method == "POST":

        if datetime.utcnow() > delivery.otp_expires_at:
            flash(
                "OTP has expired. Delivery confirmation is unavailable.",
                "danger"
            )
            return redirect(
                url_for("verify_delivery", delivery_id=delivery.id)
            )

        if delivery.otp_attempts >= 5:
            flash(
                "Maximum OTP attempts reached.",
                "danger"
            )
            return redirect(
                url_for("verify_delivery", delivery_id=delivery.id)
            )

        entered_otp = request.form.get("otp", "").strip()

        delivery.otp_attempts += 1


        if check_password_hash(
            delivery.otp_hash,
            entered_otp
        ):
            delivery.status = "Delivered"
            delivery.verified_at = datetime.utcnow()
            db.session.commit()

            # Find opted-in WhatsApp notification recipients.
            recipients = User.query.filter_by(
                company_id=current_user.company_id,
                whatsapp_notifications=True
            ).filter(
                User.phone.isnot(None)
            ).all()

            for recipient in recipients:
                app.logger.info(
                    "Delivery notification eligible for user ID %s.",
                    recipient.id
                )


            flash(
                "Delivery successfully confirmed!",
                "success"
            )
            return redirect(url_for("deliveries"))

        db.session.commit()

        flash(
            "Incorrect OTP. Please try again.",
            "danger"
        )

    return render_template(
        "delivery_verify.html",
        delivery=delivery,
        record=record
    )


# ==================================
# PHASE 15 — BILLING MANAGEMENT
# ==================================

@app.route("/billing")
@login_required
def billing_management():
    if not has_permission("billing"):
        flash("You do not have permission to access Billing.", "error")
        return redirect(url_for("dashboard"))
    billing_records = Billing.query.filter_by(
        company_id=current_user.company_id
    ).order_by(
        Billing.created_at.desc()
    ).all()

    total_invoices = len(billing_records)

    total_billed = sum(
        item.grand_total for item in billing_records
    )

    total_paid = sum(
        item.amount_paid for item in billing_records
    )

    total_outstanding = max(0, total_billed - total_paid)

    unpaid_invoices = sum(
        1 for item in billing_records
        if item.payment_status != "Paid"
    )



    return render_template(
        "billing.html",
        company=current_user.company,
        billing_records=billing_records,
        total_invoices=total_invoices,
        total_billed=total_billed,
        total_paid=total_paid,
        total_outstanding=total_outstanding,
        unpaid_invoices=unpaid_invoices
    )



# Compatibility with older templates
app.add_url_rule(
    "/billing",
    endpoint="billing",
    view_func=billing_management
)


# ==================================
# PHASE 15 — CREATE INVOICE
# ==================================

@app.route("/billing/create/<int:weighment_id>", methods=["GET", "POST"])
@login_required
def create_invoice(weighment_id):
    if not has_permission("billing"):
        flash("You do not have permission to create invoices.", "error")
        return redirect(url_for("dashboard"))

    record = Weighment.query.filter_by(
        id=weighment_id,
        company_id=current_user.company_id
    ).first_or_404()

    existing_invoice = Billing.query.filter_by(
        weighment_id=record.id,
        company_id=current_user.company_id
    ).first()

    if existing_invoice:
        flash("An invoice already exists for this weighbridge record.", "warning")
        return redirect(url_for("billing_management"))

    if request.method == "POST":

        try:
            rate = float(request.form.get("rate_per_tonne", "0"))
            gst_percent = float(request.form.get("gst_percent", "0"))

            if not math.isfinite(rate) or not math.isfinite(gst_percent):
                raise ValueError

            if rate <= 0 or gst_percent < 0 or gst_percent > 100:
                raise ValueError

            quantity_tonnes = float(record.net_weight) / 1000

            subtotal = round(quantity_tonnes * rate, 2)
            gst_amount = round(subtotal * gst_percent / 100, 2)
            grand_total = round(subtotal + gst_amount, 2)

            invoice_number = f"INV-{current_user.company_id}-{record.id:06d}"
            challan_number = f"CH-{current_user.company_id}-{record.id:06d}"

            invoice = Billing(
                company_id=current_user.company_id,
                weighment_id=record.id,
                invoice_number=invoice_number,
                challan_number=challan_number,
                rate_per_tonne=rate,
                subtotal=subtotal,
                gst_percent=gst_percent,
                gst_amount=gst_amount,
                grand_total=grand_total,
                amount_paid=0,
                payment_status="Unpaid"
            )

            try:
                db.session.add(invoice)
                db.session.commit()

                flash("Invoice created successfully!", "success")
                return redirect(
                    url_for("view_invoice", invoice_id=invoice.id)
                )

            except Exception:
                db.session.rollback()
                app.logger.exception("Invoice creation failed.")
                flash(
                    "Invoice could not be created. Please try again.",
                    "danger"
                )

        except ValueError:
            db.session.rollback()
            flash("Enter a valid rate and GST percentage.", "danger")


    return render_template(
        "invoice_create.html",
        record=record
    )


# PHASE 15 — VIEW INVOICE
@app.route("/billing/invoice/<int:invoice_id>")
@login_required
def view_invoice(invoice_id):
    if not has_permission("billing"):
        flash("You do not have permission to view invoices.", "error")
        return redirect(url_for("dashboard"))
    invoice = Billing.query.filter_by(
        id=invoice_id,
        company_id=current_user.company_id
    ).first_or_404()

    record = Weighment.query.filter_by(
        id=invoice.weighment_id,
        company_id=current_user.company_id
    ).first_or_404()

    return render_template(
        "invoice_view.html",
        invoice=invoice,
        record=record
    )


# PHASE 16 — RECORD CUSTOMER PAYMENT
@app.route("/billing/payment/<int:invoice_id>", methods=["GET", "POST"])
@login_required
def record_invoice_payment(invoice_id):
    if not has_permission("billing"):
        flash("You do not have permission to record payments.", "error")
        return redirect(url_for("dashboard"))

    invoice = Billing.query.filter_by(
        id=invoice_id,
        company_id=current_user.company_id
    ).first_or_404()

    balance = round(invoice.grand_total - invoice.amount_paid, 2)

    if request.method == "POST":
        try:
            amount = float(request.form.get("amount", "0"))

            if not math.isfinite(amount) or amount <= 0:
                raise ValueError

            if amount > balance:
                flash("Payment cannot exceed the outstanding balance.", "danger")
                return redirect(
                    url_for("record_invoice_payment", invoice_id=invoice.id)
                )

            method = request.form.get("payment_method", "Cash")

            allowed_methods = ["Cash", "UPI", "Bank Transfer", "Cheque"]

            if method not in allowed_methods:
                raise ValueError

            reference = request.form.get("reference_number", "").strip()
            notes = request.form.get("notes", "").strip()

            if len(reference) > 100 or len(notes) > 250:
                raise ValueError

            payment = InvoicePayment(
                company_id=current_user.company_id,
                billing_id=invoice.id,
                user_id=current_user.id,
                amount=round(amount, 2),
                payment_method=method,
                reference_number=reference or None,
                notes=notes or None
            )


            try:
                db.session.add(payment)

                invoice.amount_paid = round(
                    invoice.amount_paid + amount, 2
                )

                if invoice.amount_paid >= invoice.grand_total:
                    invoice.payment_status = "Paid"
                elif invoice.amount_paid > 0:
                    invoice.payment_status = "Partial"
                else:
                    invoice.payment_status = "Unpaid"

                db.session.commit()

                flash("Payment recorded successfully!", "success")

                return redirect(url_for("billing_management"))

            except Exception:
                db.session.rollback()
                app.logger.exception("Invoice payment recording failed.")
                flash(
                    "Payment could not be recorded. Please try again.",
                    "danger"
                )

        except ValueError:
            db.session.rollback()
            flash("Please enter valid payment details.", "danger")


    return render_template(
        "payment_add.html",
        invoice=invoice,
        balance=balance
    )


# PHASE 16 — PAYMENT HISTORY
@app.route("/payment-history")
@login_required
def payment_history():
    if not has_permission("billing"):
        flash("You do not have permission to view payment history.", "error")
        return redirect(url_for("dashboard"))

    payments = (
        db.session.query(
            InvoicePayment,
            Billing.invoice_number
        )
        .join(
            Billing,
            InvoicePayment.billing_id == Billing.id
        )
        .filter(
            InvoicePayment.company_id == current_user.company_id,
            Billing.company_id == current_user.company_id
        )
        .order_by(InvoicePayment.created_at.desc())
        .all()
    )

    payment_rows = []

    for payment, invoice_number in payments:
        payment.invoice_number = invoice_number
        payment_rows.append(payment)

    total_payments = sum(item.amount for item in payment_rows)
    payment_count = len(payment_rows)

    return render_template(
        "payment_history.html",
        payments=payment_rows,
        total_payments=total_payments,
        payment_count=payment_count
    )


# PHASE 17 — ADD EXPENSE
@app.route("/expenses/add", methods=["GET", "POST"])
@login_required
def add_expense():

    if not has_action_permission("expense_add"):
        flash("You do not have permission to add expenses.", "error")
        return redirect(url_for("dashboard"))

    if request.method == "POST":
        try:
            category = request.form.get("category", "").strip()
            description = request.form.get("description", "").strip()
            amount = float(request.form.get("amount", "0"))
            payment_method = request.form.get("payment_method", "Cash")
            expense_date = datetime.strptime(
                request.form.get("expense_date", ""),
                "%Y-%m-%d"
            ).date()

            allowed_categories = [
                "Fuel", "Electricity", "Labour",
                "Maintenance", "Transport", "Other"
            ]

            allowed_methods = [
                "Cash", "UPI", "Bank Transfer", "Cheque"
            ]

            if category not in allowed_categories:
                raise ValueError

            if payment_method not in allowed_methods:
                raise ValueError

            if not description or len(description) > 250:
                raise ValueError

            if not math.isfinite(amount) or amount <= 0:
                raise ValueError

            expense = Expense(
                company_id=current_user.company_id,
                user_id=current_user.id,
                category=category,
                description=description,
                amount=round(amount, 2),
                payment_method=payment_method,
                expense_date=expense_date
            )

            db.session.add(expense)
            db.session.commit()

            flash("Expense recorded successfully!", "success")

            return redirect(url_for("expense_management"))

        except ValueError:
            flash("Please enter valid expense details.", "danger")

    return render_template("expense_add.html")


# PHASE 17 — EXPENSE MANAGEMENT
@app.route("/expenses")
@login_required
def expense_management():

    if not has_action_permission("expense_view"):
        flash("You do not have permission to access Expenses.", "error")
        return redirect(url_for("dashboard"))

    expenses = Expense.query.filter_by(
        company_id=current_user.company_id
    ).filter(
        Expense.deleted_at.is_(None)
    ).order_by(
        Expense.expense_date.desc(),
        Expense.id.desc()
    ).all()

    total_expenses = sum(item.amount for item in expenses)

    total_count = len(expenses)

    category_totals = {}

    for item in expenses:
        category_totals[item.category] = (
            category_totals.get(item.category, 0) + item.amount
        )

    return render_template(
        "expenses.html",
        expenses=expenses,
        total_expenses=total_expenses,
        total_count=total_count,
        category_totals=category_totals
    )

# ==========================================
# PHASE 18A - EDIT EXPENSE
# ==========================================

@app.route("/expenses/edit/<int:expense_id>", methods=["GET", "POST"])
@login_required
def edit_expense(expense_id):

    if not has_action_permission("expense_edit"):
        flash("You do not have permission to edit expenses.", "error")
        return redirect(url_for("expense_management"))

    expense = Expense.query.filter_by(
        id=expense_id,
        company_id=current_user.company_id
    ).filter(
        Expense.deleted_at.is_(None)
    ).first_or_404()

    if request.method == "POST":
        try:
            category = request.form.get("category", "").strip()
            description = request.form.get("description", "").strip()
            amount = float(request.form.get("amount", "0"))
            payment_method = request.form.get(
                "payment_method", "Cash"
            ).strip()

            expense_date = datetime.strptime(
                request.form.get("expense_date", ""),
                "%Y-%m-%d"
            ).date()

            allowed_categories = [
                "Fuel", "Electricity", "Labour",
                "Maintenance", "Transport", "Other"
            ]

            allowed_methods = [
                "Cash", "UPI", "Bank Transfer", "Cheque"
            ]

            if category not in allowed_categories:
                raise ValueError

            if payment_method not in allowed_methods:
                raise ValueError

            if not description or len(description) > 250:
                raise ValueError

            if not math.isfinite(amount) or amount <= 0:
                raise ValueError

            expense.category = category
            expense.description = description
            expense.amount = round(amount, 2)
            expense.payment_method = payment_method
            expense.expense_date = expense_date

            db.session.commit()

            flash("Expense updated successfully!", "success")
            return redirect(url_for("expense_management"))

        except ValueError:
            db.session.rollback()
            flash("Please enter valid expense details.", "danger")

        except Exception:
            db.session.rollback()
            app.logger.exception("Expense update failed")
            flash("Expense could not be updated.", "error")

    return render_template(
        "expense_edit.html",
        expense=expense
    )


# ==========================================
# PHASE 18B - DELETE EXPENSE
# ==========================================

@app.route("/expenses/delete/<int:expense_id>", methods=["POST"])
@login_required
def delete_expense(expense_id):

    if not has_action_permission("expense_delete"):
        flash("You do not have permission to delete expenses.", "error")
        return redirect(url_for("expense_management"))

    expense = Expense.query.filter_by(
        id=expense_id,
        company_id=current_user.company_id
    ).filter(
        Expense.deleted_at.is_(None)
    ).first_or_404()

    try:
        expense.deleted_at = datetime.utcnow()
        expense.deleted_by = current_user.id

        db.session.commit()

        flash(
            "Expense moved to Recycle Bin. You can restore it later.",
            "success"
        )

    except Exception:
        db.session.rollback()
        app.logger.exception("Expense deletion failed")
        flash("Expense could not be deleted.", "error")

    return redirect(url_for("expense_management"))


# ==========================================
# CRUSHEROS PLATFORM OWNER
# ==========================================

def platform_owner_required():
    if not current_user.is_authenticated:
        return redirect(url_for("login"))

    if (
    not current_user.is_platform_owner
    or current_user.email.strip().lower() != "sahildesai42375@gmail.com"
):
        flash("Platform Owner access required.", "error")
        return redirect(url_for("dashboard"))

    return None
# ==========================================
# SHARED RECYCLE BIN - EXPENSES
# ==========================================

def is_verified_platform_owner():
    return (
        current_user.is_authenticated
        and current_user.is_platform_owner
        and current_user.email.strip().lower()
        == "sahildesai42375@gmail.com"
    )


@app.route("/recycle-bin")
@login_required
def recycle_bin():

    platform_owner = is_verified_platform_owner()

    if not platform_owner and current_user.role != "owner":
        flash("Recycle Bin access is restricted to owners.", "error")
        return redirect(url_for("dashboard"))

    # Deleted expenses
    expense_query = (
        db.session.query(Expense, Company, User)
        .join(Company, Expense.company_id == Company.id)
        .outerjoin(User, Expense.deleted_by == User.id)
        .filter(Expense.deleted_at.isnot(None))
    )

    # Deleted weighbridge slips
    weighment_query = (
        db.session.query(Weighment, Company, User)
        .join(Company, Weighment.company_id == Company.id)
        .outerjoin(User, Weighment.deleted_by == User.id)
        .filter(Weighment.deleted_at.isnot(None))
    )

    if not platform_owner:
        expense_query = expense_query.filter(
            Expense.company_id == current_user.company_id
        )

        weighment_query = weighment_query.filter(
            Weighment.company_id == current_user.company_id
        )

    deleted_expenses = expense_query.order_by(
        Expense.deleted_at.desc()
    ).all()

    deleted_weighments = weighment_query.order_by(
        Weighment.deleted_at.desc()
    ).all()

    return render_template(
        "recycle_bin.html",
        deleted_expenses=deleted_expenses,
        deleted_weighments=deleted_weighments,
        platform_owner=platform_owner
    )

@app.route(
    "/recycle-bin/expenses/<int:expense_id>/restore",
    methods=["POST"]
)
@login_required
def restore_expense(expense_id):

    platform_owner = is_verified_platform_owner()

    if not platform_owner and current_user.role != "owner":
        flash("You do not have permission to restore records.", "error")
        return redirect(url_for("dashboard"))

    query = Expense.query.filter(
        Expense.id == expense_id,
        Expense.deleted_at.isnot(None)
    )

    if not platform_owner:
        query = query.filter(
            Expense.company_id == current_user.company_id
        )

    expense = query.first_or_404()

    try:
        expense.deleted_at = None
        expense.deleted_by = None

        db.session.commit()

        flash("Expense restored successfully.", "success")

    except Exception:
        db.session.rollback()
        app.logger.exception("Expense restoration failed.")
        flash("Expense could not be restored.", "error")

    return redirect(url_for("recycle_bin"))
# ==========================================
# WEIGHBRIDGE RECYCLE BIN CONTROLS
# ==========================================

@app.route(
    "/weighment/<int:record_id>/delete",
    methods=["POST"]
)
@login_required
def delete_weighment(record_id):

    platform_owner = is_verified_platform_owner()

    if not platform_owner and current_user.role != "owner":
        flash("Only owners can delete weighbridge records.", "error")
        return redirect(url_for("weighbridge"))

    query = Weighment.query.filter(
        Weighment.id == record_id,
        Weighment.deleted_at.is_(None)
    )

    if not platform_owner:
        query = query.filter(
            Weighment.company_id == current_user.company_id
        )

    record = query.first_or_404()

    try:
        record.deleted_at = datetime.utcnow()
        record.deleted_by = current_user.id

        db.session.commit()

        flash(
            "Weighbridge slip moved to Recycle Bin. Linked records are preserved.",
            "success"
        )

    except Exception:
        db.session.rollback()
        app.logger.exception("Weighbridge deletion failed.")
        flash("Weighbridge record could not be deleted.", "error")

    return redirect(url_for("weighbridge"))

@app.route(
    "/recycle-bin/weighments/<int:record_id>/restore",
    methods=["POST"]
)
@login_required
def restore_weighment(record_id):

    platform_owner = is_verified_platform_owner()

    if not platform_owner and current_user.role != "owner":
        flash("You do not have permission to restore records.", "error")
        return redirect(url_for("dashboard"))

    query = Weighment.query.filter(
        Weighment.id == record_id,
        Weighment.deleted_at.isnot(None)
    )

    if not platform_owner:
        query = query.filter(
            Weighment.company_id == current_user.company_id
        )

    record = query.first_or_404()

    try:
        record.deleted_at = None
        record.deleted_by = None

        db.session.commit()

        flash("Weighbridge slip restored successfully.", "success")

    except Exception:
        db.session.rollback()
        app.logger.exception("Weighbridge restoration failed.")
        flash("Weighbridge slip could not be restored.", "error")

    return redirect(url_for("recycle_bin"))
@app.route("/platform")
@login_required
def platform_dashboard():

    access = platform_owner_required()
    if access:
        return access

    companies = Company.query.order_by(
        Company.id.desc()
    ).all()

    reset_requests = PasswordResetRequest.query.filter_by(
        status="pending"
    ).order_by(
        PasswordResetRequest.requested_at.asc()
    ).all()

    company_rows = []
    for company in companies:
        owner = User.query.filter_by(
            company_id=company.id,
            role="owner",
            is_platform_owner=False
        ).order_by(User.id.asc()).first()

        user_count = User.query.filter_by(
            company_id=company.id
        ).count()

        company_rows.append({
            "company": company,
            "owner": owner,
            "user_count": user_count
        })
    return render_template(
        "platform_dashboard.html",
        company_rows=company_rows,
        reset_requests=reset_requests
    )


@app.route("/platform/companies/new", methods=["GET", "POST"])
@login_required
def platform_create_company():

    access = platform_owner_required()
    if access:
        return access

    if request.method == "POST":

        company_name = request.form.get(
            "company_name", ""
        ).strip()

        plant_type = request.form.get(
            "plant_type", ""
        ).strip()

        full_name = request.form.get(
            "full_name", ""
        ).strip()

        email = request.form.get(
            "email", ""
        ).strip().lower()
        phone = request.form.get("phone", "").strip()

        if len(phone) > 20:
            flash("Phone number must be 20 characters or fewer.", "error")
            return redirect(url_for("platform_create_company"))

        password = request.form.get("password", "")
        confirm_password = request.form.get(
            "confirm_password", ""
        )

        valid_types = [
            "Crusher Plant",
            "M-Sand Plant",
            "Screening Plant",
            "Other"
        ]

        if not all([
            company_name, plant_type, full_name,
            email, password, confirm_password
        ]):
            flash("Please fill in all fields.", "error")
            return redirect(url_for("platform_create_company"))

        if plant_type not in valid_types:
            flash("Invalid plant type.", "error")
            return redirect(url_for("platform_create_company"))

        if len(password) < 8:
            flash("Password must contain at least 8 characters.", "error")
            return redirect(url_for("platform_create_company"))

        if password != confirm_password:
            flash("Passwords do not match.", "error")
            return redirect(url_for("platform_create_company"))

        existing_user = db.session.scalar(
            db.select(User).filter_by(email=email)
        )

        if existing_user:
            flash("This email is already registered.", "error")
            return redirect(url_for("platform_create_company"))

        try:
            company = Company(
                name=company_name,
                plant_type=plant_type
            )

            db.session.add(company)
            db.session.flush()

            owner = User(
                full_name=full_name,
                email=email,
                phone=phone or None,
                company_id=company.id,
                role="owner",
                is_platform_owner=False
            )

            owner.set_password(password)

            db.session.add(owner)
            db.session.commit()

        except IntegrityError:
            db.session.rollback()
            flash("This email is already registered.", "error")
            return redirect(url_for("platform_create_company"))

        except Exception:
            db.session.rollback()
            app.logger.exception(
                "Platform company creation failed."
            )
            flash(
                "Company could not be created. Please try again.",
                "error"
            )
            return redirect(url_for("add_staff"))

        flash(
            "Company and its owner account created successfully.",
            "success"
        )

        return redirect(url_for("platform_dashboard"))

    return render_template("platform_create_company.html")
# ==========================================
# PLATFORM OWNER - COMPANY ACCOUNT CONTROLS
# ==========================================

@app.route(
    "/platform/companies/<int:company_id>/pause",
    methods=["POST"]
)
@login_required
def platform_pause_company(company_id):

    access = platform_owner_required()
    if access:
        return access

    company = Company.query.get_or_404(company_id)

    if company.id == current_user.company_id:
        flash("Your Platform Owner company cannot be paused.", "error")
        return redirect(url_for("platform_dashboard"))

    if company.status == "deleted":
        flash("Restore this company before pausing it.", "error")
        return redirect(url_for("platform_dashboard"))

    if company.status == "paused":
        flash("This company is already paused.", "info")
        return redirect(url_for("platform_dashboard"))

    try:
        company.status = "paused"
        company.paused_at = datetime.utcnow()

        db.session.commit()

        flash(
            "Company paused successfully. Its users can no longer access CrusherOS.",
            "success"
        )

    except Exception:
        db.session.rollback()
        app.logger.exception("Company pause failed.")
        flash("Company could not be paused.", "error")

    return redirect(url_for("platform_dashboard"))


@app.route(
    "/platform/companies/<int:company_id>/resume",
    methods=["POST"]
)
@login_required
def platform_resume_company(company_id):

    access = platform_owner_required()
    if access:
        return access

    company = Company.query.get_or_404(company_id)

    if company.status == "deleted":
        flash("Use Restore to reactivate this deleted company.", "error")
        return redirect(url_for("platform_dashboard"))

    if company.status == "active":
        flash("This company is already active.", "info")
        return redirect(url_for("platform_dashboard"))

    try:
        company.status = "active"
        company.paused_at = None

        db.session.commit()

        flash("Company access restored successfully.", "success")

    except Exception:
        db.session.rollback()
        app.logger.exception("Company resume failed.")
        flash("Company could not be resumed.", "error")

    return redirect(url_for("platform_dashboard"))


@app.route(
    "/platform/companies/<int:company_id>/delete",
    methods=["POST"]
)
@login_required
def platform_delete_company(company_id):

    access = platform_owner_required()
    if access:
        return access

    company = Company.query.get_or_404(company_id)

    if company.id == current_user.company_id:
        flash("Your Platform Owner company cannot be deleted.", "error")
        return redirect(url_for("platform_dashboard"))

    if company.status == "deleted":
        flash("This company is already deleted.", "info")
        return redirect(url_for("platform_dashboard"))

    try:
        company.status = "deleted"
        company.deleted_at = datetime.utcnow()
        company.deleted_by = current_user.id

        db.session.commit()

        flash(
            "Company moved to Deleted Companies. Its records have not been erased.",
            "success"
        )

    except Exception:
        db.session.rollback()
        app.logger.exception("Company soft deletion failed.")
        flash("Company could not be deleted.", "error")

    return redirect(url_for("platform_dashboard"))


@app.route(
    "/platform/companies/<int:company_id>/restore",
    methods=["POST"]
)
@login_required
def platform_restore_company(company_id):

    access = platform_owner_required()
    if access:
        return access

    company = Company.query.get_or_404(company_id)

    if company.status != "deleted":
        flash("This company is not in Deleted Companies.", "info")
        return redirect(url_for("platform_dashboard"))

    try:
        company.status = "active"
        company.paused_at = None
        company.deleted_at = None
        company.deleted_by = None

        db.session.commit()

        flash(
            "Company restored successfully. Its existing records are preserved.",
            "success"
        )

    except Exception:
        db.session.rollback()
        app.logger.exception("Company restoration failed.")
        flash("Company could not be restored.", "error")

    return redirect(url_for("platform_dashboard"))


# ==========================================
# PASSWORD RESET REQUEST AND APPROVAL SYSTEM
# ==========================================

@app.route("/password-reset/request", methods=["GET", "POST"])
def password_reset_request_page():

    if current_user.is_authenticated:
        return redirect(url_for("dashboard"))

    if request.method == "POST":

        email = request.form.get("email", "").strip().lower()
        phone = request.form.get("phone", "").strip()

        if email:
            user = db.session.scalar(
                db.select(User).filter_by(email=email)
            )

            if user:
                existing_request = PasswordResetRequest.query.filter_by(
                    user_id=user.id,
                    status="pending"
                ).first()

                if not existing_request:
                    reset_request = PasswordResetRequest(
                        user_id=user.id,
                        company_id=user.company_id,
                        status="pending"
                    )

                    db.session.add(reset_request)
                    db.session.commit()

        flash(
            "If the account exists, a password reset request has been submitted for review.",
            "success"
        )

        return redirect(url_for("login"))

    return render_template("password_reset_request.html")


# ==========================================
# PLATFORM OWNER APPROVES RESET REQUEST
# ==========================================

@app.route(
    "/platform/password-resets/<int:request_id>/approve",
    methods=["POST"]
)
@login_required
def approve_password_reset(request_id):

    access = platform_owner_required()
    if access:
        return access

    reset_request = db.session.get(
        PasswordResetRequest,
        request_id
    )

    if reset_request is None or reset_request.status != "pending":
        flash("This reset request is no longer pending.", "error")
        return redirect(url_for("platform_dashboard"))

    user = db.session.get(User, reset_request.user_id)

    if user is None:
        flash("The requested user account was not found.", "error")
        return redirect(url_for("platform_dashboard"))

    # Generate a one-time reset token.
    token = secrets.token_urlsafe(32)

    reset_request.status = "approved"
    reset_request.reviewed_at = datetime.utcnow()
    reset_request.reviewed_by = current_user.id
    reset_request.token_hash = hashlib.sha256(
        token.encode("utf-8")
    ).hexdigest()
    reset_request.token_expires_at = (
        datetime.utcnow() + timedelta(minutes=30)
    )

    db.session.commit()

    # Display the token once to the Platform Owner.
    return render_template(
        "platform_reset_token.html",
        token=token,
        reset_request=reset_request,
        reset_user=user
    )


# ==========================================
# PLATFORM OWNER REJECTS RESET REQUEST
# ==========================================

@app.route(
    "/platform/password-resets/<int:request_id>/reject",
    methods=["POST"]
)
@login_required
def reject_password_reset(request_id):

    access = platform_owner_required()
    if access:
        return access

    reset_request = db.session.get(
        PasswordResetRequest,
        request_id
    )

    if reset_request is None or reset_request.status != "pending":
        flash("This reset request is no longer pending.", "error")
        return redirect(url_for("platform_dashboard"))

    reset_request.status = "rejected"
    reset_request.reviewed_at = datetime.utcnow()
    reset_request.reviewed_by = current_user.id

    db.session.commit()

    flash("Password reset request rejected.", "success")

    return redirect(url_for("platform_dashboard"))


# ==========================================
# USER SETS NEW PASSWORD USING RESET TOKEN
# ==========================================

@app.route(
    "/password-reset/<string:token>",
    methods=["GET", "POST"]
)
def password_reset_with_token(token):

    if current_user.is_authenticated:
        return redirect(url_for("dashboard"))

    token_hash = hashlib.sha256(
        token.encode("utf-8")
    ).hexdigest()

    reset_request = PasswordResetRequest.query.filter_by(
        token_hash=token_hash,
        status="approved",
        used_at=None
    ).first()

    if (
        reset_request is None
        or reset_request.token_expires_at is None
        or reset_request.token_expires_at <= datetime.utcnow()
    ):
        flash(
            "This password reset link is invalid or expired.",
            "error"
        )
        return redirect(url_for("password_reset_request_page"))

    if request.method == "POST":

        password = request.form.get("password", "")
        confirm_password = request.form.get(
            "confirm_password", ""
        )

        if len(password) < 8:
            flash("Password must contain at least 8 characters.", "error")

        elif password != confirm_password:
            flash("Passwords do not match.", "error")

        else:
            user = db.session.get(User, reset_request.user_id)

            if user is None:
                flash("User account not found.", "error")
                return redirect(url_for("login"))

            user.set_password(password)

            reset_request.status = "completed"
            reset_request.used_at = datetime.utcnow()
            reset_request.token_hash = None

            # Invalidate any other outstanding reset requests.
            other_requests = PasswordResetRequest.query.filter(
                PasswordResetRequest.user_id == user.id,
                PasswordResetRequest.id != reset_request.id,
                PasswordResetRequest.status.in_(["pending", "approved"])
            ).all()

            for other in other_requests:
                other.status = "expired"
                other.token_hash = None

            db.session.commit()

            flash(
                "Password changed successfully. Please log in.",
                "success"
            )

            return redirect(url_for("login"))

    return render_template("password_reset_form.html")

# ==========================================
# PHASE 18 — STAFF MANAGEMENT
# ==========================================

@app.route("/staff")
@login_required
def staff_management():

    if not has_permission("staff"):
        flash("Only the company owner can manage staff.", "error")
        return redirect(url_for("dashboard"))

    staff_members = User.query.filter_by(
        company_id=current_user.company_id
    ).order_by(User.id.desc()).all()

    return render_template(
        "staff.html",
        staff_members=staff_members
    )


@app.route(
    "/staff/<int:user_id>/whatsapp-notifications",
    methods=["POST"]
)
@login_required
def update_staff_whatsapp_notifications(user_id):

    if not has_permission("staff"):
        flash("Only the company owner can manage notification settings.", "error")
        return redirect(url_for("dashboard"))

    member = User.query.filter_by(
        id=user_id,
        company_id=current_user.company_id
    ).first()

    if not member:
        flash("User not found in your company.", "error")
        return redirect(url_for("staff_management"))

    enabled = request.form.get("enabled") == "1"

    if enabled and not member.phone:
        flash("Add a WhatsApp phone number before enabling notifications.", "error")
        return redirect(url_for("staff_management"))

    member.whatsapp_notifications = enabled

    try:
        db.session.commit()
        flash("WhatsApp notification preference updated.", "success")
    except Exception:
        db.session.rollback()
        app.logger.exception("WhatsApp preference update failed.")
        flash("Could not update notification preference.", "error")

    return redirect(url_for("staff_management"))

@app.route("/staff/add", methods=["GET", "POST"])
@login_required
def add_staff():

    if not has_permission("staff"):
        flash("Only the company owner can add staff.", "error")
        return redirect(url_for("dashboard"))

    if request.method == "POST":

        full_name = request.form.get("full_name", "").strip()
        email = request.form.get("email", "").strip().lower()
        phone = request.form.get("phone", "").strip()
        password = request.form.get("password", "")
        role = request.form.get("role", "").strip()

        allowed_roles = ["manager", "operator", "accountant"]

        if not all([full_name, email, password, role]):
            flash("Please fill in all required fields.", "error")
            return redirect(url_for("add_staff"))


        if role not in allowed_roles:
            flash("Invalid staff role.", "error")
            return redirect(url_for("add_staff"))

        if len(password) < 8:
            flash("Password must contain at least 8 characters.", "error")
            return redirect(url_for("add_staff"))
        if len(phone) > 20:
            flash("Phone number must be 20 characters or fewer.", "error")
            return redirect(url_for("platform_create_company"))

        existing_user = db.session.scalar(
            db.select(User).filter_by(email=email)
        )

        if existing_user:
            flash("This email is already registered.", "error")
            return redirect(url_for("add_staff"))

        try:
            staff = User(
                full_name=full_name,
                email=email,
                phone=phone or None,
                company_id=current_user.company_id,
                role=role
            )

            staff.set_password(password)

            db.session.add(staff)
            db.session.commit()

        except IntegrityError:
            db.session.rollback()
            flash(
                "This email is already registered. Please use another email.",
                "error"
            )
            return redirect(url_for("add_staff"))

        except Exception:
            db.session.rollback()
            app.logger.exception("Staff account creation failed.")
            flash(
                "Staff account could not be created. Please try again.",
                "error"
            )
            return redirect(url_for("add_staff"))

        flash("Staff account created successfully.", "success")
        return redirect(url_for("staff_management"))

    return render_template("staff_add.html")
# =====================================================
# CRUSHEROS - COMPLETE COMPANY ACCOUNT EXPORT
# PLATFORM OWNER ONLY - PAUSED COMPANIES
# =====================================================

COMPANY_EXPORT_MODELS = [
    ("Users", User, {"password_hash", "is_platform_owner"}),
    (
        "PasswordResetRequests",
        PasswordResetRequest,
        {"token_hash", "token_expires_at"}
    ),
    ("Weighments", Weighment, set()),
    ("GateExits", GateExit, set()),
    (
        "Deliveries",
        Delivery,
        {"otp_hash", "otp_expires_at", "otp_attempts"}
    ),
    ("Billing", Billing, set()),
    ("InvoicePayments", InvoicePayment, set()),
    ("Expenses", Expense, set()),
    ("Vehicles", Vehicle, set()),
    ("InventoryMaterials", InventoryMaterial, set()),
    ("StockMovements", StockMovement, set()),
    ("InventoryStockSettings", InventoryStockSetting, set()),
    ("Notifications", Notification, set()),
    ("Parties", Party, set()),
    ("PartyPayments", PartyPayment, set()),
]


def collect_company_export_data(company):

    datasets = []

    company_columns = [
        column.name for column in Company.__table__.columns
    ]

    company_row = {
        name: getattr(company, name)
        for name in company_columns
    }

    datasets.append(
        ("Company", company_columns, [company_row])
    )

    for sheet_name, model, excluded_columns in COMPANY_EXPORT_MODELS:

        columns = [
            column.name
            for column in model.__table__.columns
            if column.name not in excluded_columns
        ]

        records = model.query.filter_by(
            company_id=company.id
        ).order_by(
            model.id.asc()
        ).all()

        rows = [
            {
                name: getattr(record, name)
                for name in columns
            }
            for record in records
        ]

        datasets.append(
            (sheet_name, columns, rows)
        )

    return datasets


def safe_excel_value(value):

    if isinstance(value, str):
        if value.startswith(("=", "+", "-", "@")):
            return "'" + value

    return value


def create_company_excel(company, datasets, exported_by):

    workbook = Workbook()

    summary = workbook.active
    summary.title = "Export Summary"

    summary.append(["CRUSHEROS - COMPANY ACCOUNT EXPORT"])
    summary.append(["Company ID", company.id])
    summary.append(["Company Name", company.name])
    summary.append(["Plant Type", company.plant_type])
    summary.append(["Account Status", company.status])
    summary.append(["Paused At", company.paused_at])
    summary.append(["Exported By", exported_by])
    summary.append(["Generated At", datetime.now()])

    summary.append([])
    summary.append(["DATA GROUP", "TOTAL RECORDS"])

    for sheet_name, columns, rows in datasets:
        summary.append([sheet_name, len(rows)])

    summary.column_dimensions["A"].width = 30
    summary.column_dimensions["B"].width = 38

    for cell in summary[1]:
        cell.font = Font(bold=True, size=16, color="FFFFFF")
        cell.fill = PatternFill("solid", fgColor="1B222B")

    for cell in summary[10]:
        cell.font = Font(bold=True, color="FFFFFF")
        cell.fill = PatternFill("solid", fgColor="1B222B")

    for sheet_name, columns, rows in datasets:

        sheet = workbook.create_sheet(
            title=sheet_name[:31]
        )

        sheet.append(columns)

        for row in rows:
            sheet.append([
                safe_excel_value(row.get(column))
                for column in columns
            ])

        for cell in sheet[1]:
            cell.font = Font(bold=True, color="FFFFFF")
            cell.fill = PatternFill(
                "solid",
                fgColor="1B222B"
            )
            cell.alignment = Alignment(
                horizontal="center",
                vertical="center"
            )

        sheet.freeze_panes = "A2"

        if sheet.max_row >= 2:
            sheet.auto_filter.ref = sheet.dimensions

        for index, column_cells in enumerate(sheet.columns, 1):

            max_length = 12

            for cell in column_cells:
                value = cell.value

                if value is not None:
                    max_length = max(
                        max_length,
                        len(str(value))
                    )

                cell.alignment = Alignment(
                    vertical="center",
                    wrap_text=True
                )

            sheet.column_dimensions[
                get_column_letter(index)
            ].width = min(max_length + 2, 35)

    buffer = BytesIO()
    workbook.save(buffer)
    buffer.seek(0)

    return buffer.getvalue()


def pdf_export_text(value):

    if value is None:
        return ""

    if hasattr(value, "strftime"):
        value = value.strftime("%d-%m-%Y %H:%M:%S")

    value = str(value)

    # Built-in PDF fonts have limited Unicode support.
    # The Excel workbook retains the original full text.
    value = value.encode(
        "latin-1",
        "replace"
    ).decode("latin-1")

    return escape(value)


def create_company_pdf(company, datasets, exported_by):

    buffer = BytesIO()

    document = SimpleDocTemplate(
        buffer,
        pagesize=landscape(A4),
        rightMargin=22,
        leftMargin=22,
        topMargin=28,
        bottomMargin=28
    )

    styles = getSampleStyleSheet()

    cell_style = ParagraphStyle(
        "CrusherOSExportCell",
        parent=styles["BodyText"],
        fontName="Helvetica",
        fontSize=6,
        leading=7
    )

    header_style = ParagraphStyle(
        "CrusherOSExportHeader",
        parent=cell_style,
        fontName="Helvetica-Bold",
        textColor=colors.white
    )

    story = []

    story.append(
        Paragraph(
            "CRUSHEROS - COMPLETE COMPANY ACCOUNT EXPORT",
            styles["Title"]
        )
    )

    story.append(Spacer(1, 12))

    company_details = [
        ["Company ID", str(company.id)],
        ["Company Name", pdf_export_text(company.name)],
        ["Plant Type", pdf_export_text(company.plant_type)],
        ["Account Status", pdf_export_text(company.status)],
        [
            "Paused At",
            pdf_export_text(company.paused_at)
        ],
        [
            "Generated At",
            datetime.now().strftime("%d-%m-%Y %H:%M")
        ],
        ["Exported By", pdf_export_text(exported_by)]
    ]

    story.append(
        Table(
            company_details,
            colWidths=[130, document.width - 130]
        )
    )

    story.append(Spacer(1, 18))
    story.append(
        Paragraph("Company Data Summary", styles["Heading2"])
    )

    count_table = [
        [
            Paragraph("Data Group", header_style),
            Paragraph("Records", header_style)
        ]
    ]

    for sheet_name, columns, rows in datasets:
        count_table.append([
            Paragraph(
                pdf_export_text(sheet_name),
                cell_style
            ),
            Paragraph(str(len(rows)), cell_style)
        ])

    table = Table(
        count_table,
        colWidths=[
            document.width * 0.72,
            document.width * 0.28
        ],
        repeatRows=1
    )

    table.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#1b222b")),
        ("GRID", (0, 0), (-1, -1), 0.5, colors.grey),
        ("ROWBACKGROUNDS", (0, 1), (-1, -1), [
            colors.white,
            colors.HexColor("#edf2f7")
        ]),
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ("PADDING", (0, 0), (-1, -1), 5)
    ]))

    story.append(table)
    story.append(Spacer(1, 18))

    data_by_name = {
        name: rows for name, columns, rows in datasets
    }

    billing_rows = data_by_name.get("Billing", [])
    expense_rows = data_by_name.get("Expenses", [])
    invoice_payment_rows = data_by_name.get(
        "InvoicePayments", []
    )
    party_payment_rows = data_by_name.get(
        "PartyPayments", []
    )

    total_billed = sum(
        float(row.get("grand_total") or 0)
        for row in billing_rows
    )

    total_expenses = sum(
        float(row.get("amount") or 0)
        for row in expense_rows
    )

    total_invoice_payments = sum(
        float(row.get("amount") or 0)
        for row in invoice_payment_rows
    )

    total_party_payments = sum(
        float(row.get("amount") or 0)
        for row in party_payment_rows
    )

    story.append(
        Paragraph("Financial Summary (INR)", styles["Heading2"])
    )

    financial_rows = [
        ["Metric", "Amount"],
        ["Total Invoiced", f"{total_billed:,.2f}"],
        ["Recorded Expenses", f"{total_expenses:,.2f}"],
        [
            "Invoice Payments",
            f"{total_invoice_payments:,.2f}"
        ],
        [
            "Party Payments",
            f"{total_party_payments:,.2f}"
        ]
    ]

    financial_table = Table(
        financial_rows,
        colWidths=[
            document.width * 0.65,
            document.width * 0.35
        ]
    )

    financial_table.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#1b222b")),
        ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
        ("GRID", (0, 0), (-1, -1), 0.5, colors.grey),
        ("PADDING", (0, 0), (-1, -1), 6)
    ]))

    story.append(financial_table)
    story.append(Spacer(1, 20))

    pdf_columns = {
        "Company": [
            "id", "name", "plant_type", "status",
            "paused_at", "created_at"
        ],
        "Users": [
            "id", "full_name", "email", "phone", "role"
        ],
        "PasswordResetRequests": [
            "id", "user_id", "status",
            "requested_at", "reviewed_at"
        ],
        "Weighments": [
            "id", "created_at", "vehicle_number",
            "party_name", "material", "net_weight"
        ],
        "GateExits": [
            "id", "weighment_id", "user_id", "exited_at"
        ],
        "Deliveries": [
            "id", "weighment_id", "destination",
            "receiver_name", "receiver_phone",
            "status", "verified_at"
        ],
        "Billing": [
            "id", "invoice_number", "challan_number",
            "created_at", "grand_total",
            "amount_paid", "payment_status"
        ],
        "InvoicePayments": [
            "id", "billing_id", "amount",
            "payment_method", "reference_number",
            "created_at"
        ],
        "Expenses": [
            "id", "expense_date", "category",
            "description", "amount", "payment_method"
        ],
        "Vehicles": [
            "id", "vehicle_number", "vehicle_type",
            "owner_name", "phone"
        ],
        "InventoryMaterials": [
            "id", "material_name",
            "opening_stock_mt", "created_at"
        ],
        "StockMovements": [
            "id", "material_id", "movement_type",
            "quantity_mt", "notes", "created_at"
        ],
        "InventoryStockSettings": [
            "id", "material_id", "min_stock_mt"
        ],
        "Notifications": [
            "id", "notification_type", "title",
            "message", "is_read", "created_at"
        ],
        "Parties": [
            "id", "name", "phone",
            "gst_number", "credit_limit", "opening_balance"
        ],
        "PartyPayments": [
            "id", "party_id", "amount",
            "notes", "created_at", "user_id"
        ]
    }

    for sheet_name, columns, rows in datasets:

        story.append(
            Paragraph(
                escape(sheet_name),
                styles["Heading2"]
            )
        )

        selected_columns = [
            column
            for column in pdf_columns.get(sheet_name, columns)
            if column in columns
        ]

        if not rows:
            story.append(
                Paragraph("No records.", styles["Normal"])
            )
            story.append(Spacer(1, 10))
            continue

        table_data = [[
            Paragraph(
                escape(column.replace("_", " ").title()),
                header_style
            )
            for column in selected_columns
        ]]

        for row in rows:
            table_data.append([
                Paragraph(
                    pdf_export_text(row.get(column)),
                    cell_style
                )
                for column in selected_columns
            ])

        column_width = document.width / len(selected_columns)

        record_table = Table(
            table_data,
            colWidths=[column_width] * len(selected_columns),
            repeatRows=1,
            splitByRow=1
        )

        record_table.setStyle(TableStyle([
            ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#1b222b")),
            ("GRID", (0, 0), (-1, -1), 0.35, colors.grey),
            ("ROWBACKGROUNDS", (0, 1), (-1, -1), [
                colors.white,
                colors.HexColor("#edf2f7")
            ]),
            ("VALIGN", (0, 0), (-1, -1), "TOP"),
            ("PADDING", (0, 0), (-1, -1), 4)
        ]))

        story.append(record_table)
        story.append(Spacer(1, 14))

    document.build(story)

    buffer.seek(0)
    return buffer.getvalue()


def create_company_zip(company, pdf_data, excel_data):

    buffer = BytesIO()
    included_photos = set()

    upload_root = os.path.abspath(UPLOAD_FOLDER)
    photo_storage = get_object_storage_client()

    with zipfile.ZipFile(
        buffer,
        "w",
        compression=zipfile.ZIP_DEFLATED
    ) as archive:

        archive.writestr(
            "company_account.pdf",
            pdf_data
        )

        archive.writestr(
            "company_account.xlsx",
            excel_data
        )

        records = Weighment.query.filter_by(
            company_id=company.id
        ).all()

        for record in records:

            photo_reference = (record.vehicle_photo or "").strip()

            if not photo_reference or photo_reference in included_photos:
                continue

            filename = os.path.basename(photo_reference)

            if "/" in photo_reference:
                if not photo_storage:
                    app.logger.error(
                        "Object storage is not configured; photo skipped "
                        "for weighment %s.",
                        record.id
                    )
                    continue

                try:
                    stored_object = photo_storage.get_object(
                        Bucket=NEON_STORAGE_BUCKET,
                        Key=photo_reference
                    )
                    photo_bytes = stored_object["Body"].read()

                    archive.writestr(
                        f"vehicle_photos/{filename}",
                        photo_bytes
                    )
                    included_photos.add(photo_reference)

                except Exception:
                    app.logger.exception(
                        "Could not export private photo for weighment %s.",
                        record.id
                    )

                continue

            # Legacy local photo support for the existing Oregon deployment.
            source_path = os.path.abspath(
                os.path.join(UPLOAD_FOLDER, filename)
            )

            try:
                safe_path = (
                    os.path.commonpath([
                        upload_root,
                        source_path
                    ]) == upload_root
                )
            except ValueError:
                safe_path = False

            if safe_path and os.path.isfile(source_path):
                archive.write(
                    source_path,
                    f"vehicle_photos/{filename}"
                )
                included_photos.add(photo_reference)

        readme = (
            "CRUSHEROS COMPANY ACCOUNT EXPORT\n"
            f"Company: {company.name}\n"
            f"Company ID: {company.id}\n"
            f"Generated: {datetime.now()}\n\n"
            "Included files:\n"
            "- company_account.pdf\n"
            "- company_account.xlsx\n"
            "- vehicle_photos/ (available uploaded photos)\n\n"
            "Security:\n"
            "Password hashes, OTP hashes and password-reset tokens "
            "are excluded.\n"
        )

        archive.writestr("README.txt", readme)

    buffer.seek(0)
    return buffer


@app.route(
    "/platform/companies/<int:company_id>/export/<string:export_format>"
)
@login_required
def platform_export_company(company_id, export_format):

    access = platform_owner_required()

    if access:
        return access

    export_format = export_format.lower()

    if export_format not in ("pdf", "excel", "zip"):
        flash("Unsupported company export format.", "error")
        return redirect(url_for("platform_dashboard"))

    company = Company.query.get_or_404(company_id)

    if company.status != "paused":
        flash(
            "Only paused company accounts can be exported.",
            "error"
        )
        return redirect(url_for("platform_dashboard"))

    try:
        datasets = collect_company_export_data(company)

        safe_name = (
            secure_filename(company.name)
            or f"company_{company.id}"
        )

        filename_base = (
            f"CrusherOS_{safe_name}_Account_"
            f"{datetime.now().strftime('%Y%m%d_%H%M%S')}"
        )

        if export_format == "excel":

            data = create_company_excel(
                company,
                datasets,
                current_user.email
            )

            app.logger.info(
                "Company Excel export generated for company ID %s.",
                company.id
            )

            return send_file(
                BytesIO(data),
                mimetype=(
                    "application/vnd.openxmlformats-officedocument."
                    "spreadsheetml.sheet"
                ),
                as_attachment=True,
                download_name=filename_base + ".xlsx"
            )

        pdf_data = create_company_pdf(
            company,
            datasets,
            current_user.email
        )

        if export_format == "pdf":

            app.logger.info(
                "Company PDF export generated for company ID %s.",
                company.id
            )

            return send_file(
                BytesIO(pdf_data),
                mimetype="application/pdf",
                as_attachment=True,
                download_name=filename_base + ".pdf"
            )

        excel_data = create_company_excel(
            company,
            datasets,
            current_user.email
        )

        archive = create_company_zip(
            company,
            pdf_data,
            excel_data
        )

        app.logger.info(
            "Complete company ZIP export generated for company ID %s.",
            company.id
        )

        return send_file(
            archive,
            mimetype="application/zip",
            as_attachment=True,
            download_name=filename_base + ".zip"
        )

    except Exception:
        app.logger.exception(
            "Company account export failed for company ID %s.",
            company_id
        )

        flash(
            "Company export failed. Please check the application log.",
            "error"
        )

        return redirect(url_for("platform_dashboard"))

if __name__ == "__main__":

    with app.app_context():
        db.create_all()

    print("================================")
    print("CrusherOS Database Ready")
    print("Weighbridge Module Ready")
    print("Inventory Module Ready")
    print("Party & Customer Module Ready")
    print("================================")

    app.run(
    host="0.0.0.0",
    port=5000,
    debug=False
)