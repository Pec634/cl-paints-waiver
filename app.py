from flask import Flask, render_template, request, jsonify, render_template_string, session, redirect, url_for, abort, flash, send_file, g
from functools import wraps
from flask_sqlalchemy import SQLAlchemy
from sqlalchemy.exc import SQLAlchemyError, IntegrityError
from datetime import datetime, timedelta
from decimal import Decimal, InvalidOperation
from io import BytesIO, StringIO
from pathlib import Path
from dateutil.relativedelta import relativedelta
from werkzeug.security import check_password_hash, generate_password_hash
from werkzeug.exceptions import BadRequest
import hashlib
import hmac
import json
import csv
import phonenumbers
import secrets
import resend
import os
import cloudinary
import cloudinary.uploader
from cloudinary.exceptions import Error as CloudinaryError
from dotenv import load_dotenv
from email_validator import EmailNotValidError, validate_email
from business_settings import DEFAULTS as DEFAULT_BUSINESS_SETTINGS
from waiver_eligibility import UK_ZONE, expiry_window, signed_waiver_status, uk_today, paint_age_warning, parse_waiver_age
from waiver_search import find_waivers, search_query

load_dotenv()

cloudinary.reset_config()
cloudinary.config(secure=True)

ADMIN_PASSWORD = os.environ.get("ADMIN_PASSWORD")
ADMIN_EMAIL = os.environ.get("ADMIN_EMAIL", "")
RESEND_API_KEY = os.environ.get("RESEND_API_KEY")
GOOGLE_MAPS_API_KEY = os.environ.get("GOOGLE_MAPS_API_KEY", "")

TERMS_VERSION = "2027-01-01"
TERMS_TEMPLATE_PATH = Path(__file__).parent / "templates" / "terms_and_liability.html"
resend.api_key = RESEND_API_KEY

ADMIN_PASSWORD = os.environ.get("ADMIN_PASSWORD")


def admin_required(view_function):
    @wraps(view_function)
    def wrapped_view(*args, **kwargs):
        if session.get('pos_staff_id'):
            access=app.extensions.get('pos_access')
            if not access:abort(403)
            denied=access.authorize()
            return denied if denied is not None else view_function(*args, **kwargs)
        if not session.get("admin_authenticated"):
            if request.headers.get('Accept') == 'application/json':
                return {'error':'Your admin session has ended. Sign in again, then retry.'}, 401
            remember_passkey_return('admin')
            return redirect(url_for("admin_login"))
        now = datetime.utcnow().timestamp()
        previous = session.get('admin_last_activity', now)
        if now - previous > 1800:
            session.pop('admin_authenticated', None)
            session.pop('admin_last_activity', None)
            if request.headers.get('Accept') == 'application/json':
                return {'error':'Your admin session has expired. Sign in again, then retry.'}, 401
            remember_passkey_return('admin')
            return redirect(url_for('admin_login', expired=1))
        if request.endpoint not in ('pos_widget_summary','pos_app_update_manifest','pos_app_update_download','pos_widget_device_prepare','pos_widget_device_authorise','pos_widget_device_identity') and (request.endpoint not in ('pos_stock', 'pos_waiver_search', 'admin_participants') or request.headers.get('X-Portal-Refresh') != '1'):
            session['admin_last_activity'] = now
        return view_function(*args, **kwargs)

    return wrapped_view

app = Flask(__name__)

app.secret_key = os.environ.get("SECRET_KEY", secrets.token_hex(32))
app.config.update(SESSION_COOKIE_HTTPONLY=True, SESSION_COOKIE_SAMESITE='Lax',
                  SESSION_COOKIE_SECURE=os.getenv('RENDER', '').lower() == 'true')

DATABASE_URL = os.environ.get("DATABASE_URL")

if DATABASE_URL:
    # Render/PostgreSQL production database
    if DATABASE_URL.startswith("postgres://"):
        DATABASE_URL = DATABASE_URL.replace(
            "postgres://",
            "postgresql+psycopg2://",
            1
        )
    elif DATABASE_URL.startswith("postgresql://"):
        DATABASE_URL = DATABASE_URL.replace(
            "postgresql://",
            "postgresql+psycopg2://",
            1
        )

    app.config["SQLALCHEMY_DATABASE_URI"] = DATABASE_URL
else:
    # Local development database
    app.config["SQLALCHEMY_DATABASE_URI"] = "sqlite:///cl_paints_waivers.db"
app.config["SQLALCHEMY_TRACK_MODIFICATIONS"] = False

db = SQLAlchemy(app)

class Waiver(db.Model):
    id = db.Column(db.Integer, primary_key=True)

    @property
    def public_reference(self):
        from record_ids import record_reference
        return record_reference('W', self.id, self.signed_date)

    customer_id = db.Column(
    db.Integer,
    db.ForeignKey("customer.id"),
    nullable=True
    )

    customer = db.relationship(
        "Customer",
        backref=db.backref("waivers", lazy=True)
    )

    waiver_reference = db.Column(
        db.String(30),
        unique=True,
        nullable=False
    )

    responsible_first_name = db.Column(db.String(100), nullable=False)
    responsible_last_name = db.Column(db.String(100), nullable=False)
    responsible_email = db.Column(db.String(255), nullable=False)
    responsible_account_id = db.Column(db.Integer, db.ForeignKey('client_account.id'), index=True)

    signed_date = db.Column(db.DateTime, nullable=False)
    expiry_date = db.Column(db.DateTime, nullable=False)

    status = db.Column(
        db.String(30),
        nullable=False,
        default="Valid"

    )
    is_archived = db.Column(db.Boolean, nullable=False, default=False)
    archived_at = db.Column(db.DateTime, nullable=True)
    archived_by = db.Column(db.String(100), nullable=True)

    event_name = db.Column(db.String(200), nullable=False)
    event_date = db.Column(db.Date, nullable=True)
    event_id = db.Column(db.Integer, db.ForeignKey('event.id', ondelete='SET NULL'), index=True)

    @property
    def current_status(self):
        return signed_waiver_status(self)

    marketing_consent = db.Column(
        db.Boolean,
        nullable=False,
        default=False

    )

    terms_version = db.Column(db.String(50), nullable=False)
    terms_snapshot = db.Column(db.Text, nullable=False)

    liability_acknowledged = db.Column(
        db.Boolean,
        nullable=False,
        default=False
        )


    responsible_authority = db.Column(
        db.Boolean,
        nullable=False,
        default=False
    )

    responsible_accuracy = db.Column(
        db.Boolean,
        nullable=False,
        default=False
    )

    signature_text = db.Column(
        db.String(255),
        nullable=False
    )

class Participant(db.Model):
    id = db.Column(db.Integer, primary_key=True)

    @property
    def loyalty_reference(self):
        from record_ids import record_reference
        return record_reference('L', self.id, self.waiver.signed_date)

    waiver_id = db.Column(
        db.Integer,
        db.ForeignKey("waiver.id"),
        nullable=False
    )

    first_name = db.Column(db.String(100), nullable=False)
    last_name = db.Column(db.String(100), nullable=False)
    age = db.Column(db.Integer, nullable=False)
    gender = db.Column(db.String(30), nullable=False)
    # Null means not disclosed (including older waivers), never "no allergy".
    allergy_status = db.Column(db.String(3), nullable=True)
    allergy_details = db.Column(db.String(250), nullable=True)
    allergy_consent_version = db.Column(db.String(30), nullable=True)

    @property
    def paint_age_warning(self):
        warning = paint_age_warning(self.age)
        if warning:
            return warning
        if any(record.used_at for record in self.renewal_records):
            return 'Renewed — use the newer signed waiver.'
        return ''

    @property
    def paint_ingredient_review(self):
        # Computed on demand for authenticated staff views; never stored or sent.
        from face_paint_allergies import ingredient_review
        return ingredient_review(self.allergy_details if self.allergy_status == 'yes' else None)


    waiver = db.relationship(
        "Waiver",
        backref=db.backref("participants", lazy=True)
    )

from event_countdown import event_start, parse_start, till_timer_catalog


class Event(db.Model):
    __tablename__ = "event"
    id = db.Column(db.Integer, primary_key=True)
    booking_id = db.Column(db.Integer, db.ForeignKey("booking.id"), nullable=True)
    booking_day_number = db.Column(db.Integer, nullable=True)
    start_time = db.Column(db.Time, nullable=True)
    finish_time = db.Column(db.Time, nullable=True)
    event_address = db.Column(db.Text, nullable=True)

    name = db.Column(
        db.String(200),
        nullable=False
    )

    event_date = db.Column(
        db.Date,
        nullable=True
    )

    status = db.Column(
        db.String(30),
        nullable=False,
        default="Open"
    )

    is_current = db.Column(
        db.Boolean,
        nullable=False,
        default=False
    )

    __table_args__ = (
        db.UniqueConstraint(
            "booking_id",
            "booking_day_number",
            name="uq_event_booking_day",
        ),
    )

class Booking(db.Model):
    id = db.Column(db.Integer, primary_key=True)

    @property
    def public_reference(self):
        from record_ids import record_reference
        return record_reference('B', self.id, self.submitted_at)
    submitted_at = db.Column(db.DateTime, nullable=False, default=datetime.now)
    request_type = db.Column(db.String(30), nullable=False)
    client_type = db.Column(db.String(30), nullable=False)
    business_name = db.Column(db.String(200), nullable=True)
    title = db.Column(db.String(30), nullable=True)
    job_title = db.Column(db.String(120), nullable=True)
    first_name = db.Column(db.String(100), nullable=False)
    last_name = db.Column(db.String(100), nullable=False)
    date_of_birth = db.Column(db.Date, nullable=True)
    is_over_18 = db.Column(db.Boolean, nullable=False)
    ethnicity = db.Column(db.String(100), nullable=False)
    ethnicity_detail = db.Column(db.String(150), nullable=True)
    religion = db.Column(db.String(100), nullable=False)
    client_address = db.Column(db.Text, nullable=False)
    phone = db.Column(db.String(50), nullable=False)
    email = db.Column(db.String(255), nullable=False)
    event_date = db.Column(db.Date, nullable=False)
    single_date = db.Column(db.Boolean, nullable=False)
    additional_event_dates = db.Column(db.Text, nullable=True)
    event_schedule = db.Column(db.Text, nullable=True)
    start_time = db.Column(db.String(5), nullable=False)
    finish_time = db.Column(db.String(5), nullable=False)
    event_address = db.Column(db.Text, nullable=False)
    publicity_type = db.Column(db.String(30), nullable=False)
    charge_type = db.Column(db.String(30), nullable=False)
    location_type = db.Column(db.String(30), nullable=False)
    event_type = db.Column(db.String(150), nullable=False)
    theme = db.Column(db.String(200), nullable=False)
    expected_attendees = db.Column(db.Integer, nullable=True)
    celebrates_christmas_easter = db.Column(db.Boolean, nullable=True)
    additional_info = db.Column(db.Text, nullable=True)
    pitch_fee_required = db.Column(db.Boolean, nullable=False)
    payment_preference = db.Column(db.String(40), nullable=False)
    promo_code = db.Column(db.String(100), nullable=True)
    signature = db.Column(db.String(200), nullable=False)
    company_signature = db.Column(db.String(200), nullable=True)
    liability_acknowledged = db.Column(db.Boolean, nullable=False)
    terms_accepted_at = db.Column(db.DateTime, nullable=False)
    terms_version = db.Column(db.String(30), nullable=False)
    status = db.Column(db.String(30), nullable=False, default="Under Review")
    travel_charge = db.Column(db.Numeric(10, 2), nullable=False, default=0)
    total_event_cost = db.Column(db.Numeric(10, 2), nullable=False, default=0)
    internal_notes = db.Column(db.Text, nullable=True)
    referral_verified = db.Column(db.Boolean, nullable=True)

class ReferralCode(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    code = db.Column(db.String(100), nullable=False, unique=True, index=True)
    expires_at = db.Column(db.Date, nullable=True)
    active = db.Column(db.Boolean, nullable=False, default=True)


class ReferralCodeUse(db.Model):
    code = db.Column(db.String(100), primary_key=True)
    used_at = db.Column(db.DateTime, nullable=False, default=datetime.now)


class ReportLocation(db.Model):
    outcode = db.Column(db.String(10), primary_key=True)
    latitude = db.Column(db.Float, nullable=False)
    longitude = db.Column(db.Float, nullable=False)
    town = db.Column(db.String(255), nullable=False, default="")
    updated_at = db.Column(db.DateTime, nullable=False, default=datetime.now)


class BusinessSetting(db.Model):
    key = db.Column(db.String(50), primary_key=True)
    value = db.Column(db.Text, nullable=False)


from studio_community import models as studio_community_models
StudioDesign, StudioReport, StudioFavourite = studio_community_models(db)
app.extensions['studio_community_models'] = (StudioDesign, StudioReport, StudioFavourite)


class ClientAccount(db.Model):
    email_changed_at = db.Column(db.DateTime)
    @property
    def account_number(self):
        return f'CL-A-{self.id:04d}' if self.id is not None else ''

    id = db.Column(db.Integer, primary_key=True)
    email = db.Column(db.String(255), nullable=False, unique=True)
    first_name = db.Column(db.String(100), nullable=False)
    last_name = db.Column(db.String(100), nullable=False)
    phone = db.Column(db.String(50), nullable=False, default="")
    address = db.Column(db.Text, nullable=False, default="")
    created_at = db.Column(db.DateTime, nullable=False, default=datetime.now)


class ClientLoginEvent(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    client_id = db.Column(db.Integer, db.ForeignKey('client_account.id'), nullable=False, index=True)
    signed_in_at = db.Column(db.DateTime, nullable=False, default=datetime.utcnow, index=True)
    method = db.Column(db.String(20), nullable=False)
    remembered = db.Column(db.Boolean, nullable=False, default=False)


app.extensions['client_login_event_model'] = ClientLoginEvent


class ClientLoginCode(db.Model):
    id = db.Column(db.String(64), primary_key=True)
    email = db.Column(db.String(255), nullable=False, index=True)
    first_name = db.Column(db.String(100), nullable=False, default="")
    last_name = db.Column(db.String(100), nullable=False, default="")
    mode = db.Column(db.String(10), nullable=False)
    code_hash = db.Column(db.String(64), nullable=False)
    ip_hash = db.Column(db.String(64), nullable=False, index=True)
    created_at = db.Column(db.DateTime, nullable=False, default=datetime.now)
    expires_at = db.Column(db.DateTime, nullable=False)
    attempts = db.Column(db.Integer, nullable=False, default=0)
    consumed = db.Column(db.Boolean, nullable=False, default=False)


class ClientRewardOwner(db.Model):
    code = db.Column(db.String(100), primary_key=True)
    client_id = db.Column(db.Integer, db.ForeignKey('client_account.id'), nullable=False, index=True)

from booking_rewards import define_models as define_booking_reward_models, register as register_booking_rewards
BookingReward, BookingRewardHistory = define_booking_reward_models(db)
register_booking_rewards(app, db, Booking, ClientAccount, BookingReward, BookingRewardHistory)


class ClientEnquiry(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    client_id = db.Column(db.Integer, db.ForeignKey('client_account.id'), nullable=False)
    subject = db.Column(db.String(150), nullable=False)
    message = db.Column(db.Text, nullable=False)
    created_at = db.Column(db.DateTime, nullable=False, default=datetime.now)

class AdminCredential(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    password_hash = db.Column(db.String(255), nullable=False)
    updated_at = db.Column(db.DateTime, nullable=False, default=datetime.now)

class AdminPasswordReset(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    token_hash = db.Column(db.String(64), nullable=False, unique=True, index=True)
    created_at = db.Column(db.DateTime, nullable=False, default=datetime.now)
    expires_at = db.Column(db.DateTime, nullable=False)
    used_at = db.Column(db.DateTime, nullable=True)

class Customer(db.Model):
    id = db.Column(db.Integer, primary_key=True)

    customer_number = db.Column(
        db.String(30),
        unique=True,
        nullable=False
    )

    first_name = db.Column(
        db.String(100),
        nullable=False
    )

    last_name = db.Column(
        db.String(100),
        nullable=False
    )

    email = db.Column(
        db.String(255),
        unique=True,
        nullable=False
    )

    email_verified = db.Column(
        db.Boolean,
        nullable=False,
        default=False
    )

    created_at = db.Column(
        db.DateTime,
        nullable=False,
        default=datetime.now
    )

    updated_at = db.Column(
        db.DateTime,
        nullable=False,
        default=datetime.now,
        onupdate=datetime.now
    )

class MoodboardImage(db.Model):
    content_digest = db.Column(db.String(64), unique=True)
    __tablename__ = "moodboard_image"

    id = db.Column(db.Integer, primary_key=True)

    title = db.Column(
        db.String(200),
        nullable=False
    )

    image_url = db.Column(
        db.String(500),
        nullable=False
    )

    storage_id = db.Column(
        db.String(300),
        nullable=True
    )

    active = db.Column(
        db.Boolean,
        nullable=False,
        default=True
    )

    design_type = db.Column(
    db.String(20),
    nullable=False,
    default="large"
    )

    created_at = db.Column(
        db.DateTime,
        nullable=False,
        default=datetime.now
    )

class MoodboardImageFile(db.Model):
    image_id = db.Column(db.Integer, db.ForeignKey("moodboard_image.id"), primary_key=True)
    token = db.Column(db.String(48), nullable=False, unique=True)
    content = db.Column(db.LargeBinary, nullable=False)
    mime = db.Column(db.String(30), nullable=False)


class EventMoodboardImage(db.Model):
    __tablename__ = "event_moodboard_image"

    id = db.Column(db.Integer, primary_key=True)

    event_id = db.Column(
        db.Integer,
        db.ForeignKey("event.id"),
        nullable=False
    )

    image_id = db.Column(
        db.Integer,
        db.ForeignKey("moodboard_image.id"),
        nullable=False
    )

    sort_order = db.Column(
        db.Integer,
        nullable=False,
        default=0
    )

    event = db.relationship("Event")

    image = db.relationship("MoodboardImage")

    __table_args__ = (
        db.UniqueConstraint(
            "event_id",
            "image_id",
            name="uq_event_moodboard_image"
        ),
    )

from loyalty import define_models
loyalty_models = define_models(db)
from client_notifications import define_notification_models
notification_models = define_notification_models(db)
from booking_email_delivery import define_model as define_booking_email_delivery
BookingEmailDelivery = define_booking_email_delivery(db)
from email_delivery_queue import define_model as define_email_delivery_job, provider_token
EmailDeliveryJob = define_email_delivery_job(db)
from booking_drafts import define_model as define_booking_draft
from booking_sources import BOOKING_SOURCES, BOOKING_SOURCE_DETAIL_LIMIT, booking_source, booking_source_detail
app.jinja_env.globals["booking_sources"] = BOOKING_SOURCES
app.jinja_env.globals["booking_source_detail_limit"] = BOOKING_SOURCE_DETAIL_LIMIT
BookingDraft = define_booking_draft(db)
from client_notifications import define_read_model
app.extensions['notification_read_model'] = define_read_model(db)
from business_tools import define_models as define_tool_models
tool_models = define_tool_models(db)
from sumup_invoices import define_model as define_invoice_model
BookingInvoice = define_invoice_model(db)
from invoice_documents import define_model as define_invoice_document_model
InvoiceDocument = define_invoice_document_model(db)
from booking_preparation_pack import define_model as define_booking_pack_model
from booking_preparation_pack import define_library_model as define_booking_pack_library_model
BookingPreparationPack = define_booking_pack_model(db)
BookingPackLibrary = define_booking_pack_library_model(db)
from booking_preparation_pack import define_revision_model as define_booking_pack_revision_model
BookingPackRevision = define_booking_pack_revision_model(db)
from booking_cashup import define_model as define_cashup_model
BookingCashup = define_cashup_model(db)
from cashup_invoice_payments import define_allocation_model
CashReceiptAllocation = define_allocation_model(db)
from payment_reconciliation import define_model as define_payment_reconciliation
PaymentReconciliation = define_payment_reconciliation(db)
from cash_journal import define_model as define_cash_movement_model
CashMovement = define_cash_movement_model(db)
from pitch_fees import define_model as define_pitch_fee_allocation
PitchFeeAllocation = define_pitch_fee_allocation(db)
from pitch_fees import define_extra_models as define_pitch_fee_extra_models
PitchFeeDeadline, PitchFeeCorrection = define_pitch_fee_extra_models(db)
from pitch_fee_documents import define_model as define_pitch_fee_document
PitchFeeDocument = define_pitch_fee_document(db)
from cash_journal import define_event_float_outcome_model, define_till_count_model
TillDenominationRecord = define_till_count_model(db)
EventFloatOutcome = define_event_float_outcome_model(db)
from staff_timesheets import define_models as define_staff_time_models
staff_time_models = define_staff_time_models(db)
from daily_handovers import define_model as define_handover_model
DailyHandover = define_handover_model(db)
from historical_finances import define_model as define_financial_correction_model
BookingFinancialCorrection = define_financial_correction_model(db)
from booking_requests import define_model as define_booking_request_model
BookingRequest = define_booking_request_model(db)
from booking_messages import define_model as define_booking_message_model
from booking_messages import define_attachment_model as define_booking_message_attachment_model
BookingMessage = define_booking_message_model(db)
BookingMessageAttachment = define_booking_message_attachment_model(db)
from booking_lifecycle import define_models as define_booking_lifecycle_models
booking_lifecycle_models = define_booking_lifecycle_models(db)
from portal_experience import define_model as define_portal_read_model
PortalRead = define_portal_read_model(db)
from record_imports import define_models as define_record_import_models
record_import_models = define_record_import_models(db)
from legacy_waivers import define_model as define_legacy_waiver_model
LegacyWaiver = define_legacy_waiver_model(db)
from waiver_renewals import define_model as define_waiver_renewal_model
WaiverRenewal = define_waiver_renewal_model(db, loyalty_models[3])
from phone_push import define_models as define_phone_push_models
phone_push_models = define_phone_push_models(db)
from admin_client_profiles import define_model as define_admin_client_note
AdminClientNote = define_admin_client_note(db)
from participant_photos import define_model as define_participant_photo, lock_photo_query
ParticipantPhoto = define_participant_photo(db)
from email_media import define_model as define_email_media
EmailMedia = define_email_media(db)
from client_features import define_model as define_client_preference_model
ClientEmailPreference = define_client_preference_model(db)
app.extensions['client_email_preference_model'] = ClientEmailPreference
from kiosk import define_model as define_kiosk_model
from marketing import define_models as define_marketing_models, define_design_models
marketing_models = define_marketing_models(db)
from business_promotions import define_models as define_promotion_models
promotion_models = define_promotion_models(db)
from admin_security import define_models as define_admin_security_models
admin_security_models = define_admin_security_models(db)
from native_forms import define_models as define_native_form_models
native_form_models = define_native_form_models(db)
from wedding_followups import define_model as define_wedding_followup_model
WeddingFollowup = define_wedding_followup_model(db)
from photo_library import define_models as define_photo_library_models
from equipment_checklist import define_models as define_equipment_models
equipment_models = define_equipment_models(db)
photo_library_models = define_photo_library_models(db)
from website_reports import define_models as define_website_report_models
website_report_model = define_website_report_models(db)
from qr_analytics import define_models as define_qr_models
qr_models = define_qr_models(db)
app.extensions['qr_models'] = qr_models
from qr_analytics import define_metadata as define_qr_metadata
app.extensions['qr_metadata_model'] = define_qr_metadata(db)
from website_enquiries import define_models as define_website_enquiry_models
website_enquiry_models = define_website_enquiry_models(db)
from sumup_checkout import define_model as define_sumup_checkout
SumupCheckout = define_sumup_checkout(db)
from pos import define_model as define_pos_sale
PosSale = define_pos_sale(db)
from pos import define_product_model as define_pos_product
PosProduct = define_pos_product(db)
from pos_finances import define_refund_model
PosRefund = define_refund_model(db)
from pos_staff import define_models as define_pos_staff_models
pos_staff_models = define_pos_staff_models(db)
from staff_return_to_work import define_models as define_return_to_work_models
return_to_work_models = define_return_to_work_models(db)
from portal_passkeys import define_models as define_passkey_models
from portal_passkeys import passkey_signin_confirmation, remember_passkey_return
PortalPasskey, PasskeyChallenge = define_passkey_models(db)
from pos_operations import define_models as define_pos_operation_models
pos_operation_models = define_pos_operation_models(db)
from staff_reports import define_models as define_staff_report_models
staff_report_models = define_staff_report_models(db)
from connecteam_rota import define_model as define_rota_model
ConnecteamShiftLink = define_rota_model(db)
app.extensions['marketing_design_models'] = define_design_models(db)
KioskSession = define_kiosk_model(db)
from client_addresses import define_model as define_address_model, FIELDS as BILLING_ADDRESS_FIELDS, read_address, format_address
ClientBillingAddress = define_address_model(db)
from booking_access import define_model as define_booking_access
BookingAccess = define_booking_access(db)
from outgoing_emails import define_model as define_outgoing_email
OutgoingEmail = define_outgoing_email(db)
app.extensions['client_billing_address_model'] = ClientBillingAddress

@app.context_processor
def billing_address_context():
    return dict(billing_address_fields=BILLING_ADDRESS_FIELDS,
                moodboard_prices=get_moodboard_prices)


def get_moodboard_prices():
    prices = {'small': '3.50', 'large': '5.00'}
    for size in prices:
        setting = db.session.get(BusinessSetting, 'moodboard_price_' + size)
        if setting is not None:
            prices[size] = setting.value
    return prices

from cl_creates import define_models as define_creates_models
from creates_collection import define_model as define_creates_collection_model
CreatesCollectionSlot = define_creates_collection_model(db)
creates_models = define_creates_models(db)
from moodboard_payments import define_model as define_moodboard_order
MoodboardOrder = define_moodboard_order(db)
from income_report import define_model as define_income_receipt
IncomeReceipt = define_income_receipt(db)

from client_email_change import define_model as define_email_change, register as register_email_change
ClientEmailChange = define_email_change(db)

def generate_customer_number():
    while True:
        number = secrets.randbelow(1000000)
        customer_number = f"CLP-C-{number:06d}"

        existing = Customer.query.filter_by(
            customer_number=customer_number
        ).first()

        if not existing:
            return customer_number

@app.get("/admin/dashboard")
@admin_required
def admin_dashboard():
    from cl_creates import next_order_action
    from payment_workflow import ACTIVE_PAYMENT_STATUSES
    from rewards import fetch_one

    today = uk_today()
    expiry_start, expiry_limit = expiry_window(today)
    valid_waivers = Waiver.query.filter(
        Waiver.is_archived.is_(False), Waiver.status != "Superseded",
        Waiver.expiry_date >= expiry_start)
    expiring_query = valid_waivers.filter(Waiver.expiry_date < expiry_limit)
    pending_query = Booking.query.filter_by(status="Under Review")
    upcoming = []
    confirmed_booking_count = 0
    overdue_bookings = []
    outstanding_balance = overdue_balance = Decimal(0)
    active = Booking.query.filter(Booking.status.in_(ACTIVE_PAYMENT_STATUSES)).all()
    payments = app.extensions['booking_payment_summaries'](active)
    for booking in active:
        payment = payments[booking.id]
        outstanding_balance += payment['outstanding']
        if payment['outstanding'] > 0 and payment['balance_due'] and payment['balance_due'] < today:
            overdue_balance += payment['outstanding']
            overdue_bookings.append({"booking": booking, "amount": payment["outstanding"],
                                     "due_date": payment["balance_due"]})
        if booking.status != 'Accepted':
            continue
        confirmed_booking_count += 1
        for event_index, event in enumerate(booking_schedule_events(booking)):
            try:
                event_date = datetime.strptime(event["date"], "%Y-%m-%d").date()
            except (KeyError, TypeError, ValueError):
                continue
            if event_date >= today:
                upcoming.append({"booking": booking, "event": event, "event_key": f"b:{booking.id}:{event_index}", "date": event_date,
                                 "days_until": (event_date - today).days,
                                 "starts": event_start(event_date, event.get("start_time")),
                                 "outstanding": payment["outstanding"]})
    upcoming.sort(key=lambda item: (item["date"], item["event"].get("start_time", "")))
    upcoming_visible = upcoming[:12]
    overdue_bookings.sort(key=lambda item: (item["due_date"], item["booking"].id))
    from email_delivery_queue import CLAIM_TIMEOUT, now as email_now

    delivery_queue = app.extensions['email_delivery_queue']
    job = delivery_queue.Job
    email_actions = job.query.filter(db.or_(job.status.in_(('failed', 'review')),
        db.and_(job.status == 'sending', job.attempted_at < email_now() - CLAIM_TIMEOUT)))
    booking_email_actions = email_actions.filter(job.kind == 'booking').count()
    email_action_count = email_actions.count()
    actions = []
    for booking in pending_query.order_by(Booking.submitted_at, Booking.id).limit(15):
        actions.append(dict(label='Booking to review', detail=f'{booking.first_name} {booking.last_name} · {booking.public_reference}',
                            due=booking.submitted_at.date(), link=url_for('admin_booking_detail', booking_id=booking.id), priority=2))
    for waiver in expiring_query.order_by(Waiver.expiry_date, Waiver.id).limit(15):
        actions.append(dict(label='Waiver expiring', detail=f'{waiver.responsible_first_name} {waiver.responsible_last_name} · {waiver.public_reference}',
                            due=waiver.expiry_date.date(), link=url_for('admin_waiver_detail', waiver_id=waiver.id), priority=4))
    web_enquiries = website_enquiry_models[0].query.filter_by(status='new')
    for enquiry in web_enquiries.order_by(website_enquiry_models[0].created_at, website_enquiry_models[0].id).limit(15):
        actions.append(dict(label='New website enquiry', detail=f'{enquiry.name} · {enquiry.subject}',
                            due=enquiry.created_at.date(), link=url_for('communications_public_enquiry', enquiry_id=enquiry.id), priority=1))
    EnquiryWorkflow = tool_models[3]
    portal_enquiries = ClientEnquiry.query.outerjoin(EnquiryWorkflow, EnquiryWorkflow.enquiry_id == ClientEnquiry.id).filter(
        db.or_(EnquiryWorkflow.status.is_(None), EnquiryWorkflow.status == 'new'),
        ClientEnquiry.id.notin_(db.select(BookingRequest.enquiry_id)))
    for enquiry in portal_enquiries.order_by(ClientEnquiry.created_at, ClientEnquiry.id).limit(15):
        actions.append(dict(label='New client enquiry', detail=enquiry.subject, due=enquiry.created_at.date(),
                            link=url_for('communications_messages', view='enquiries', q=enquiry.subject[:100],
                                         _anchor=f'enquiry-{enquiry.id}'), priority=1))
    orders = creates_models[0].query.filter(creates_models[0].status.notin_(['Shipped', 'Ready for collection']))
    for order in orders.order_by(creates_models[0].created_at, creates_models[0].id).limit(15):
        actions.append(dict(label=next_order_action(order), detail=f'CL Creates · {order.number} · {order.first_name} {order.last_name}',
                            due=order.created_at.date(), link=url_for('creates_order', order_id=order.id), priority=3))
    if email_action_count:
        label = 'Booking email failures' if booking_email_actions == email_action_count else 'Email delivery needs attention'
        actions.append(dict(label=label, detail=f'{email_action_count} delivery records to review',
                            due=today, link=url_for('communications_outgoing', _anchor='delivery-queue'), priority=0))
    unresolved = SumupCheckout.query.filter_by(recorded=False, provider_id=None).count()
    if unresolved:
        actions.append(dict(label='Unresolved checkout attempts', detail=f'{unresolved} attempts to check in Finance Checks',
                            due=today, link=url_for('payments_overview', filter='finance_review'), priority=0))
    # Add actual outstanding staff checks and owner-configured review dates to
    # the existing action list. Paused rules do not create reminder actions.
    readiness=app.extensions.get('event_workspace_readiness')
    staff_actions=[]
    if readiness:
        for event_key,row in readiness(through=today+timedelta(days=7)).items():
            outstanding=[check for check in row['checks'] if check['needs_attention'] and check['event_date']>=today]
            if outstanding:
                issues=sum(check['status']=='Issue reported' for check in outstanding)
                event_date=outstanding[0]['event_date']
                staff_actions.append(dict(label='Staff check issue' if issues else 'Staff checks need attention',
                    detail=f"{len(outstanding)} check(s) for {event_date.strftime('%d %b')} · {issues} reported issue(s)",
                    due=event_date,link=url_for('event_day_dashboard',date=event_date.isoformat(),focus=event_key),priority=0 if issues else 2))
        actions.extend(sorted(staff_actions,key=lambda item:item['due'])[:15])
    document_service=app.extensions.get('document_review_snapshot')
    document_reviews=document_service() if document_service else dict(items=[],version=None,error=False)
    document_actions=[dict(label='Document review overdue' if item['due']<today else 'Document review due',
        detail=item['title'],due=item['due'],link=url_for('admin_document_review_page'),priority=1 if item['due']<today else 3)
        for item in document_reviews['items'] if item['due']<=today+timedelta(days=30)]
    actions.extend(document_actions[:15])
    planning_actions=app.extensions['planning_dashboard_actions']()
    actions.extend(planning_actions)
    missing_pitch_docs = CashMovement.query.filter(CashMovement.kind.in_(('pitch_fee','pitch_refund')),
        ~db.exists().where(PitchFeeDocument.movement_id == CashMovement.id))
    missing_pitch_count = missing_pitch_docs.count()
    pitch_actions = []
    for movement in missing_pitch_docs.order_by(CashMovement.recorded_at,CashMovement.id).limit(15):
        pitch_actions.append(dict(label='Pitch fee document missing',
            detail=f"Payment #{movement.id} · £{movement.amount:.2f} · {movement.reason[:90]}",
            due=movement.payment_date or movement.recorded_at.date(),
            link=url_for('admin_pitch_fee_documents', movement_id=movement.id), priority=2))
    overdue_pitch_actions = []
    for booking in Booking.query.join(PitchFeeDeadline,PitchFeeDeadline.booking_id==Booking.id).filter(
        Booking.status.in_(('Accepted','Completed','Under Review','Awaiting Payment')),PitchFeeDeadline.due_date<today).distinct():
        for fee in app.extensions['pitch_fee_tracker'](booking)['rows']:
            if fee['overdue']:
                overdue_pitch_actions.append(dict(label='Pitch fee overdue',
                    detail=f"{booking.public_reference} · {fee['date'].strftime('%d %b %Y')} · £{fee['remaining']:.2f} left",
                    due=fee['deadline'],link=url_for('admin_booking_detail',booking_id=booking.id,_anchor='pitch-fee-tracker'),priority=1))
    actions.extend(pitch_actions)
    actions.extend(sorted(overdue_pitch_actions,key=lambda item:item['due'])[:15])
    staff_return_summary = app.extensions['staff_return_dashboard']()
    if staff_return_summary and (staff_return_summary['off'] or staff_return_summary['restricted']):
        actions.insert(0, dict(label='Staff absence / return-to-work review',
            detail=f"{staff_return_summary['off']} not cleared · {staff_return_summary['restricted']} restricted",
            due=today, link=url_for('staff_return_to_work', _anchor='current-staff-records'),
            priority=0 if staff_return_summary['off'] else 1))
    staff_return_action_count = int(bool(staff_return_summary and (staff_return_summary['off'] or staff_return_summary['restricted'])))
    reward_count = fetch_one("SELECT COUNT(*) AS total FROM referrals WHERE status = 'earned'")["total"]
    return render_template(
        "admin_dashboard.html", today=today, outstanding_balance=outstanding_balance,
        dashboard_actions=actions, staff_return_summary=staff_return_summary, document_reviews=document_reviews, missing_pitch_count=missing_pitch_count,
        review_csrf=session.setdefault('client_csrf', secrets.token_urlsafe(32)),
        till_float=app.extensions['till_float_view'](),
        event_float=app.extensions['event_float_view'](
            today, selected_key=request.args.get('float_event', ''), show_recent=True),
        saved_booking_draft_count=app.extensions['booking_drafts'].active().count(),
        overdue_balance=overdue_balance, overdue_booking_count=len(overdue_bookings),
        dashboard_action_total=(pending_query.count() + expiring_query.count() + web_enquiries.count()
                                + portal_enquiries.count() + orders.count() + bool(email_action_count) + bool(unresolved) + len(staff_actions) + len(document_actions) + len(planning_actions) + missing_pitch_count + len(overdue_pitch_actions) + staff_return_action_count),
        pending_count=pending_query.count(),
        awaiting_payment_count=Booking.query.filter_by(status="Awaiting Payment").count(),
        client_signup_count=ClientAccount.query.count(),
        client_signup_month_count=ClientAccount.query.filter(
            ClientAccount.created_at >= datetime.combine(today.replace(day=1), datetime.min.time())).count(),
        valid_waiver_count=valid_waivers.count(), reward_count=reward_count,
        upcoming_bookings=upcoming_visible, upcoming_booking_count=len({item["booking"].id for item in upcoming}),
        preparation_checklists=app.extensions['booking_checklists'](
            list({item['booking'].id for item in upcoming_visible})),
        confirmed_booking_count=confirmed_booking_count)


@app.get("/waiver")
def waiver():
    return """
    <!doctype html>
    <html>
    <head>
        <title>CL Paints Waiver</title>
    </head>
    <body style="font-family: Arial, sans-serif; text-align:center; padding:60px 20px;">
        <h1>CL Paints</h1>
        <p>Please use the waiver link or QR code provided for your event.</p>
        <footer>Bringing colour to life - One face at time</footer>
    </body>
    </html>
    """


@app.get("/waiver/event/<int:event_id>")
def waiver_event(event_id):
    event = db.session.get(Event, event_id)

    if event is None:
        return "Event not found.", 404

    if event.status == 'Archived':
        return 'This event has finished. Its waiver link is closed.', 410

    state=app.extensions['event_waiver_state'](event)
    response=app.make_response(render_template('waiver.html',current_event=event,responsible_account=get_current_client(),waiver_live=state))
    response.headers['Cache-Control']='private, no-store'
    return response

@app.get('/waiver/event/<int:event_id>/status')
def waiver_event_status(event_id):
    event=db.session.get(Event,event_id)
    if not event or event.status=='Archived': abort(410)
    response=jsonify(app.extensions['event_waiver_state'](event))
    response.headers['Cache-Control']='private, no-store'
    response.headers['X-Robots-Tag']='noindex, nofollow'
    return response

SOCIAL_WAIVER_NAME = 'Social Media'


@app.get('/waiver/social-media')
def social_media_waiver():
    response = app.make_response(render_template(
        'waiver.html', social_waiver=True, social_waiver_name=SOCIAL_WAIVER_NAME,
        responsible_account=get_current_client(),
        client_csrf=session.setdefault('social_waiver_csrf', secrets.token_urlsafe(32))))
    response.headers['Cache-Control'] = 'private, no-store'
    return response


@app.post('/api/waivers/social-media')
def create_social_media_waiver():
    token = session.get('social_waiver_csrf')
    if not token or not secrets.compare_digest(token, request.headers.get('X-CSRF-Token', '')):
        return jsonify(success=False, error='Please reopen the waiver form and try again.'), 400
    return save_waiver(request.get_json(silent=True), None, account=get_current_client(), social_waiver=True)


def social_waiver_link():
    return get_business_settings()['public_app_url'].rstrip('/') + url_for('social_media_waiver')


@app.get('/admin/events/social-media/waiver/qr')
@admin_required
def admin_social_waiver_qr():
    return event_printable_qr('social_media_waiver', 'social-media-waiver.svg',
                              origin=get_business_settings()['public_app_url'])


@app.get('/admin/events/social-media/waiver/qr.png')
@admin_required
def admin_social_waiver_png():
    import qrcode
    output = BytesIO()
    qrcode.make(social_waiver_link()).save(output, format='PNG')
    output.seek(0)
    return send_file(output, mimetype='image/png', download_name='social-media-waiver.png')


def saved_event_moodboard_images(event_id):
    return MoodboardImage.query.join(EventMoodboardImage).filter(
        EventMoodboardImage.event_id == event_id, MoodboardImage.active.is_(True)
    ).order_by(EventMoodboardImage.sort_order, EventMoodboardImage.id).all()


@app.get('/moodboard/event/<int:event_id>')
def event_moodboard(event_id):
    event = db.get_or_404(Event, event_id)
    if event.status == 'Archived':
        return 'This event has finished. Its moodboard link is closed.', 410
    images = saved_event_moodboard_images(event.id)
    basket_key = 'moodboard_basket_' + str(event.id)
    previous = session.get(basket_key)
    if not previous or MoodboardOrder.query.filter_by(token=previous).first():
        session[basket_key] = secrets.token_hex(24)
    response = app.make_response(render_template('event_moodboard.html', event=event, images=images,
        basket_token=session[basket_key], client_csrf=session.setdefault('client_csrf', secrets.token_urlsafe(32))))
    response.headers['Cache-Control'] = 'no-store'
    return response


@app.get('/admin/events/<int:event_id>/waiver/qr')
@admin_required
def admin_event_waiver_qr(event_id):
    db.get_or_404(Event, event_id)
    return event_printable_qr('waiver_event', f'waiver-event-{event_id}.svg', event_id=event_id)


def event_printable_qr(endpoint, filename, *, origin=None, **params):
    from io import BytesIO
    from flask import send_file
    import qrcode
    import qrcode.image.svg
    output = BytesIO()
    destination = url_for(endpoint, _external=not origin, **params)
    if origin:
        destination = origin.rstrip('/') + destination
    qrcode.make(destination, image_factory=qrcode.image.svg.SvgPathImage).save(output)
    output.seek(0)
    return send_file(output, mimetype='image/svg+xml',
                     download_name=filename)


@app.get('/admin/events/printables')
@admin_required
def event_printables():
    access = app.extensions['pos_access']
    if not can_open_event_printables(access):
        abort(403)
    archived = request.args.get('view') == 'archived'
    event_id = request.args.get('event_id', type=int)
    events = Event.query.filter(Event.status == 'Archived' if archived else Event.status != 'Archived').order_by(Event.id.desc()).all()
    event = next((item for item in events if item.id == event_id), None)
    allowed = access.allowed
    tools = []
    if event:
        if allowed('admin_event_waiver_print'):
            tools.append(('Waiver sign', url_for('admin_event_waiver_print', event_id=event.id)))
        if allowed('admin_event_moodboard_print'):
            tools.extend((label, url_for('admin_event_moodboard_print', event_id=event.id, layout=layout)) for label, layout in (
                ('Combined QR sign', 'sign'), ('A4 moodboard sheets', None), ('Individual moodboard photos', 'photos'),
            ))
        if allowed('loyalty.printable') and app.extensions['kiosk_public_event'](event) and db.session.get(loyalty_models[0], event.id):
            tools.append(('Loyalty sign', url_for('loyalty.printable', event_id=event.id)))
    return render_template('admin_event_printables.html', events=events, event=event, archived=archived, tools=tools,
                           social_waiver_url=social_waiver_link() if allowed('admin_social_waiver_qr') else None)


@app.get('/admin/events/<int:event_id>/waiver/print')
@admin_required
def admin_event_waiver_print(event_id):
    event = db.get_or_404(Event, event_id)
    return render_template('admin_waiver_printable.html', event=event)


@app.get('/admin/events/<int:event_id>/moodboard/qr')
@admin_required
def admin_event_moodboard_qr(event_id):
    db.get_or_404(Event, event_id)
    return event_printable_qr('event_moodboard', f'moodboard-event-{event_id}.svg', event_id=event_id)


@app.get('/admin/events/<int:event_id>/account/qr')
@admin_required
def admin_event_account_qr(event_id):
    db.get_or_404(Event, event_id)
    return event_printable_qr('client.login', 'cl-paints-account.svg')


SIGN_PUBLIC_LINKS = {
    'cl-creates': ('CL Creates', 'creates_shop', 'public_app_url'),
    'website': ('CL Paints website', 'website_home', 'website'),
}


@app.get('/admin/events/<int:event_id>/<any("cl-creates","website"):link>/qr')
@admin_required
def admin_event_public_link_qr(event_id, link):
    db.get_or_404(Event, event_id)
    _, endpoint, setting = SIGN_PUBLIC_LINKS[link]
    return event_printable_qr(endpoint, f'{link}-qr.svg', origin=get_business_settings()[setting])


@app.get('/admin/events/<int:event_id>/moodboard/print')
@admin_required
def admin_event_moodboard_print(event_id):
    event = db.get_or_404(Event, event_id)
    layout = request.args.get('layout')
    if layout == 'sign':
        allowed = app.extensions['pos_access'].allowed
        sources = [
            ('moodboard', 'Moodboard', 'admin_event_moodboard_qr'),
            ('waiver', 'Event waiver', 'admin_event_waiver_qr'),
            ('account', 'Sign up / sign in', 'admin_event_account_qr'),
        ]
        loyalty_setup_url = None
        if allowed('loyalty.qr') and app.extensions['kiosk_public_event'](event):
            if db.session.get(loyalty_models[0], event.id):
                sources.append(('loyalty', 'Loyalty check-in', 'loyalty.qr'))
            elif allowed('loyalty.event_admin'):
                loyalty_setup_url = url_for('loyalty.event_admin', event_id=event.id)
        qr_codes = [dict(key=key, label=label, url=url_for(endpoint, event_id=event.id))
                    for key, label, endpoint in sources if allowed(endpoint)]
        if allowed('admin_event_public_link_qr'):
            qr_codes.extend(
                dict(key=link, label=label, url=url_for('admin_event_public_link_qr', event_id=event.id, link=link))
                for link, (label, _, _) in SIGN_PUBLIC_LINKS.items()
            )
        return render_template('admin_moodboard_printable.html', event=event, sign_only=True,
                               qr_codes=qr_codes, loyalty_setup_url=loyalty_setup_url)

    groups = event_design_groups(EventMoodboardImage, event_id, get_moodboard_prices(), include_ids=True)
    template = 'admin_moodboard_photo_print.html' if layout == 'photos' else 'admin_moodboard_printable.html'
    return render_template(template, event=event, sign_only=False, groups=groups)


def moodboard_library_result(*, messages=(), error=None, status=200, **data):
    if request.headers.get("Accept") == "application/json":
        if error is not None:
            return jsonify(success=False, error=error), status
        return jsonify(success=True, messages=[
            {"category": category, "message": message} for category, message in messages
        ], **data)
    for category, message in messages:
        flash(message, category)
    if error is not None and ("error", error) not in messages:
        flash(error, "error")
    return redirect(url_for("admin_moodboard"))


@app.post("/admin/moodboard/upload")
@admin_required
def admin_moodboard_upload():
    import hashlib
    from PIL import Image

    design_type = request.form.get("design_type", "large").strip().lower()
    if design_type not in ("large", "small"):
        design_type = "large"
    config = cloudinary.config()
    use_cloudinary = bool(config.cloud_name and config.api_key and config.api_secret)
    uploaded_images = []
    duplicates = skipped = 0
    legacy_local = {hashlib.sha256(content).hexdigest() for (content,) in db.session.query(MoodboardImageFile.content)
        .join(MoodboardImage).filter(MoodboardImage.content_digest.is_(None)).yield_per(10)}

    for file in request.files.getlist("images"):
        if not file or not file.filename:
            continue
        content = file.stream.read(10_000_001)
        if len(content) > 10_000_000:
            skipped += 1
            continue
        digest = hashlib.sha256(content).hexdigest()
        if digest in legacy_local or MoodboardImage.query.filter_by(content_digest=digest).first():
            duplicates += 1
            continue
        try:
            with Image.open(BytesIO(content), formats=("JPEG", "PNG", "WEBP")) as source:
                mime = Image.MIME[source.format]
                source.verify()
        except (OSError, SyntaxError, ValueError, Image.DecompressionBombError):
            skipped += 1
            continue
        title = os.path.splitext(file.filename)[0].replace("_", " ").replace("-", " ").strip()
        token = secrets.token_urlsafe(24)
        image = MoodboardImage(title=title[:200] or "Moodboard Image", active=True,
            design_type=design_type, content_digest=digest, image_url=url_for("moodboard_image_file", token=token))
        db.session.add(image)
        try:
            db.session.flush()
        except IntegrityError:
            db.session.rollback()
            duplicates += 1
            continue
        if use_cloudinary:
            try:
                result = cloudinary.uploader.upload(BytesIO(content), folder="cl-paints/moodboard", resource_type="image")
            except (CloudinaryError, ValueError):
                db.session.rollback()
                skipped += 1
                continue
            image.image_url, image.storage_id = result["secure_url"], result["public_id"]
        else:
            db.session.add(MoodboardImageFile(image_id=image.id, token=token, content=content, mime=mime))
        db.session.commit()
        uploaded_images.append(image)
    messages = []
    if uploaded_images:
        messages.append(("success", f"Uploaded {len(uploaded_images)} image(s) to the Moodboard Library."))
    if duplicates:
        messages.append(("info", f"Skipped {duplicates} duplicate image(s) already in the library."))
    if skipped:
        message = f"{skipped} image(s) could not be uploaded. Use valid JPG, PNG or WebP files up to 10 MB."
        if not uploaded_images and not duplicates:
            return moodboard_library_result(error=message, status=400)
        messages.append(("error", message))
    if not messages:
        return moodboard_library_result(error="Choose an image to upload.", status=400)
    cards = []
    if uploaded_images and request.headers.get("Accept") == "application/json":
        prices = get_moodboard_prices()
        for image in reversed(uploaded_images):
            cards.append({
                "id": image.id,
                "design_type": image.design_type,
                "html": render_template("_moodboard_library_card.html", image=image, prices=prices),
            })
    return moodboard_library_result(messages=messages, cards=cards)


@app.get("/moodboard/images/<token>")
def moodboard_image_file(token):
    image = db.one_or_404(db.select(MoodboardImageFile).join(MoodboardImage)
                          .where(MoodboardImageFile.token == token, MoodboardImage.active.is_(True)))
    response = send_file(BytesIO(image.content), mimetype=image.mime)
    response.headers["X-Content-Type-Options"] = "nosniff"
    return response

@app.post("/admin/moodboard/<int:image_id>/rename")
@admin_required
def admin_moodboard_rename(image_id):
    image = db.session.get(MoodboardImage, image_id)

    if image is None:
        return moodboard_library_result(error="This image is no longer in the library.", status=404)

    title = request.form.get("title")
    design_type = request.form.get("design_type")

    if title is not None:
        title = title.strip()
        if not title or len(title) > 200:
            return moodboard_library_result(error="Enter a title of 1 to 200 characters.", status=400)

    if design_type is not None:
        design_type = design_type.strip().lower()
        if design_type not in ("large", "small"):
            return moodboard_library_result(error="Choose a design category.", status=400)

    if title is None and design_type is None:
        return moodboard_library_result(error="Enter a title or choose a design category.", status=400)

    if title is not None:
        image.title = title
    if design_type is not None:
        image.design_type = design_type

    db.session.commit()

    return moodboard_library_result(
        messages=(("success", "Image changes saved."),),
        image={"id": image.id, "title": image.title, "design_type": image.design_type},
    )


@app.post("/admin/moodboard/<int:image_id>/delete")
@admin_required
def admin_moodboard_delete(image_id):
    image = db.session.get(MoodboardImage, image_id)

    if image is None:
        return moodboard_library_result(error="This image is no longer in the library.", status=404)

    # Remove this image from any events first
    EventMoodboardImage.query.filter_by(
        image_id=image.id
    ).delete()

    if image.storage_id:
        try:
            cloudinary.uploader.destroy(image.storage_id, resource_type="image")
        except (CloudinaryError, ValueError):
            db.session.rollback()
            return moodboard_library_result(
                error="The image could not be removed from Cloudinary. Check the storage configuration and try again.",
                status=502,
            )
    else:
        image_file = db.session.get(MoodboardImageFile, image.id)
        if image_file:
            db.session.delete(image_file)
            db.session.flush()

    db.session.delete(image)
    db.session.commit()

    return moodboard_library_result(messages=(("success", "Image deleted."),), deleted_id=image_id)

@app.get("/admin/moodboard")
@admin_required
def admin_moodboard():
    images = MoodboardImage.query.order_by(
        MoodboardImage.created_at.desc(), MoodboardImage.id.desc()
    ).all()

    return render_template(
        "admin_moodboard.html",
        images=images,
        client_csrf=session.setdefault('client_csrf', secrets.token_urlsafe(32))
    )


@app.post('/admin/moodboard/prices')
@admin_required
def admin_moodboard_prices():
    if not session.get('client_csrf') or not secrets.compare_digest(
            session['client_csrf'], request.form.get('csrf_token', '')):
        abort(400)
    prices = {}
    for size in ('small', 'large'):
        try:
            value = Decimal(request.form.get(size + '_price', ''))
            if not value.is_finite() or value < 0 or value > 9999 or value != value.quantize(Decimal('0.01')):
                raise ValueError
        except (InvalidOperation, ValueError):
            return 'Enter a price from £0 to £9,999 with up to two decimal places.', 400
        prices[size] = format(value, '.2f')
    for size, value in prices.items():
        key = 'moodboard_price_' + size
        setting = db.session.get(BusinessSetting, key)
        if setting is None:
            db.session.add(BusinessSetting(key=key, value=value))
        else:
            setting.value = value
    db.session.commit()
    return redirect(url_for('admin_moodboard', prices_saved='yes'))

@app.get("/admin/events/<int:event_id>/moodboard")
@admin_required
def admin_event_moodboard(event_id):
    event = db.session.get(Event, event_id)

    if event is None:
        return redirect(url_for("admin_events"))

    images = MoodboardImage.query.filter_by(
        active=True
    ).order_by(
        MoodboardImage.created_at.desc()
    ).all()

    selected_rows = EventMoodboardImage.query.filter_by(
        event_id=event.id
    ).all()

    selected_image_ids = {
        row.image_id for row in selected_rows
    }

    return render_template(
        "admin_event_moodboard.html",
        event=event,
        images=images,
        selected_image_ids=selected_image_ids
    )

def lock_event_moodboard(event_id, *, allow_archived):
    events = Event.query.filter_by(id=event_id)
    if not allow_archived:
        events = events.filter(Event.status != 'Archived')
    # An update serialises moodboard edits and copies on PostgreSQL and SQLite.
    return events.update({Event.status: Event.status}, synchronize_session=False)


def replace_event_moodboard(event_id, image_ids):
    EventMoodboardImage.query.filter_by(event_id=event_id).delete()
    db.session.add_all([
        EventMoodboardImage(event_id=event_id, image_id=image_id, sort_order=index)
        for index, image_id in enumerate(image_ids)
    ])


@app.post("/admin/events/<int:event_id>/moodboard")
@admin_required
def admin_event_moodboard_save(event_id):
    if not lock_event_moodboard(event_id, allow_archived=True):
        return redirect(url_for('admin_events'))
    selected_ids = dict.fromkeys(request.form.getlist('image_ids', type=int))
    available_ids = set(db.session.scalars(db.select(MoodboardImage.id).where(
        MoodboardImage.id.in_(selected_ids), MoodboardImage.active.is_(True)
    )))
    replace_event_moodboard(event_id, [image_id for image_id in selected_ids if image_id in available_ids])
    db.session.commit()
    return redirect(url_for('admin_event_moodboard', event_id=event_id))


@app.post('/admin/events/<int:event_id>/moodboard/copy')
@admin_required
def admin_event_moodboard_copy(event_id):
    csrf = session.get('client_csrf')
    if not csrf or not secrets.compare_digest(csrf, request.form.get('csrf_token', '')):
        abort(400)
    destination_id = request.form.get('destination_event_id', type=int)
    if not destination_id or destination_id == event_id:
        abort(400)

    source = db.get_or_404(Event, event_id)
    if not lock_event_moodboard(destination_id, allow_archived=False):
        abort(404)
    destination = db.session.get(Event, destination_id)
    image_ids = [image.id for image in saved_event_moodboard_images(source.id)]
    destination_ids = list(db.session.scalars(db.select(EventMoodboardImage.image_id).where(
        EventMoodboardImage.event_id == destination_id
    ).order_by(EventMoodboardImage.sort_order, EventMoodboardImage.id)))
    view = 'archived' if request.form.get('view') == 'archived' else None
    history_endpoint = 'event_moodboard_editor' if request.form.get('return_to') == 'moodboard_editor' else 'admin_events'
    history_url = url_for(history_endpoint, view=view, moodboard_history_id=event_id,
                          _anchor='event-moodboard-history')

    if not image_ids:
        flash('This moodboard has no available designs to copy.', 'moodboard-history-error')
        return redirect(history_url)
    if destination_ids != image_ids and destination_ids and request.form.get('replace') != 'yes':
        flash(f'{destination.name} already has saved designs. Tick Replace existing designs to copy over them.',
              'moodboard-history-error')
        return redirect(history_url)

    source_name, destination_name = source.name, destination.name
    try:
        if destination_ids != image_ids:
            replace_event_moodboard(destination_id, image_ids)
        db.session.commit()
    except IntegrityError:
        db.session.rollback()
        flash('The selected designs changed while copying. Review the moodboard and try again.',
              'moodboard-history-error')
        return redirect(history_url)

    flash(f'Copied the moodboard from {source_name} to {destination_name}.', 'moodboard-history-success')
    return redirect(url_for(history_endpoint, moodboard_history_id=destination_id,
                            _anchor='event-moodboard-history'))

@app.post('/api/waivers/account')
@app.post("/api/waivers/event/<int:event_id>")
def create_waiver(event_id=None):
    account = get_current_client() if event_id is None else None
    if event_id is None:
        if account is None:
            return jsonify(success=False, error='Sign in to complete your waiver.'), 401
        import hmac
        if not session.get('client_csrf') or not hmac.compare_digest(session['client_csrf'], request.headers.get('X-CSRF-Token', '')):
            abort(400)
    current_event = db.session.get(Event, event_id) if event_id is not None else None

    if event_id is not None and current_event is None:
        return jsonify({
            "success": False,
            "error": "Event not found."
        }), 404

    if current_event and not app.extensions['event_waiver_accepting'](current_event):
        return jsonify({
            "success": False,
            "error": "New waiver submissions are currently closed."
        }), 403

    return save_waiver(request.get_json(), current_event, account=account)


def save_waiver(data, current_event, *, account=None, till_reference=None, social_waiver=False, renewal=None):
    if not isinstance(data, dict) or not data:
        return jsonify({
            "success": False,
            "error": "No waiver data received."
        }), 400

    if till_reference:
        saved = Waiver.query.filter_by(waiver_reference=till_reference).first()
        if saved:
            return waiver_success(saved, from_till=True, deliver=False)

    adult = {}
    for field, limit in (('responsible_first_name', 100), ('responsible_last_name', 100),
                         ('responsible_email', 255), ('signature_text', 255)):
        value = account.email if account and field == 'responsible_email' else data.get(field)
        if not isinstance(value, str) or not value.strip():
            return jsonify({
                "success": False,
                "error": f"Missing required field: {field}"
            }), 400
        value = value.strip()
        if len(value) > limit:
            return jsonify({
                "success": False,
                "error": f"Keep {field.replace('_', ' ')} to {limit} characters or fewer."
            }), 400
        adult[field] = value

    email = adult['responsible_email']
    if '@' not in email or '.' not in email.split('@')[-1]:
        return jsonify({
            "success": False,
            "error": "Please enter a valid email address."
        }), 400
    if till_reference or social_waiver:
        try:
            email = validate_email(email, check_deliverability=False).normalized
        except EmailNotValidError:
            return jsonify(success=False, error='Please enter a valid email address.'), 400
        adult['responsible_email'] = email

    participants = data.get('participants')
    if not isinstance(participants, list) or not 1 <= len(participants) <= 4:
        return jsonify(success=False, error='A waiver must contain between 1 and 4 participants.'), 400

    people = []
    for person in participants:
        if not isinstance(person, dict):
            return jsonify(success=False, error='Check the details for each participant.'), 400
        first_name, last_name = person.get('first_name'), person.get('last_name')
        if not all(isinstance(name, str) and 1 <= len(name.strip()) <= 100 for name in (first_name, last_name)):
            return jsonify(success=False, error='Each participant must have a first and last name of up to 100 characters each.'), 400
        try:
            age = parse_waiver_age(person.get('age'))
        except (TypeError, ValueError, OverflowError) as error:
            return jsonify(success=False, error=f'Participant {len(people)+1}: {error}'), 400
        gender = person.get('gender')
        if gender not in ('Male', 'Female', 'Gender Neutral'):
            return jsonify(success=False, error='Invalid participant gender.'), 400
        allergy = person.get('allergy_status')
        if allergy not in ('yes', 'no'):
            return jsonify(success=False, error='Declare an allergy or select No known allergies for every participant.'), 400
        if allergy in ('yes', 'no') and person.get('allergy_consent') is not True:
            return jsonify(success=False, error='Confirm consent to record the allergy answer. If you do not wish to record it online, speak to staff privately.'), 400
        details = person.get('allergy_details')
        if allergy == 'yes' and (not isinstance(details, str) or not 1 <= len(details.strip()) <= 250):
            return jsonify(success=False, error='Enter the declared allergy (up to 250 characters), or speak to staff privately before submitting.'), 400
        disclosed = allergy in ('yes', 'no')
        people.append(dict(first_name=first_name.strip(), last_name=last_name.strip(), age=age, gender=gender,
                           allergy_status=allergy if disclosed else None,
                           allergy_details=details.strip() if allergy == 'yes' else None,
                           allergy_consent_version='2026-12-24-v2' if disclosed else None))

    if renewal and not renewal.accepts(adult, people):
        return jsonify(success=False,error='The responsible email and participant name must match the original waiver. Contact CL Paints if your details have changed.'),400

    acknowledgements = ('liability_acknowledged', 'responsible_authority', 'responsible_accuracy')
    if any(data.get(key) is not True for key in acknowledgements):
        return jsonify(success=False, error='All required declarations must be confirmed.'), 400
    marketing_consent = data.get('marketing_consent', False)
    if not isinstance(marketing_consent, bool):
        return jsonify(success=False, error='Invalid marketing consent value.'), 400

    try:
        terms_snapshot = TERMS_TEMPLATE_PATH.read_text(encoding='utf-8')
    except OSError:
        return jsonify(success=False, error='The waiver terms could not be loaded. Please try again.'), 500

    now = datetime.now(UK_ZONE).replace(tzinfo=None)
    reference = till_reference
    while not reference:
        candidate = f'CLP-W-{now:%Y%m%d}-{secrets.token_hex(2).upper()}'
        if not Waiver.query.filter_by(waiver_reference=candidate).first():
            reference = candidate

    try:
        customer = Customer.query.filter(db.func.lower(Customer.email) == email.lower()).first()
        if not customer:
            customer = Customer(customer_number=generate_customer_number(), first_name=adult['responsible_first_name'],
                                last_name=adult['responsible_last_name'], email=email, email_verified=False)
            db.session.add(customer)
        event_name = SOCIAL_WAIVER_NAME if social_waiver else (current_event.name if current_event else ('Till waiver' if till_reference else 'Account waiver'))
        waiver = Waiver(
            customer=customer,
            waiver_reference=reference,
            responsible_account_id=account.id if account else None,
            signed_date=now,
            expiry_date=now + relativedelta(months=12),
            status='Valid',
            event_name=event_name,
            event_date=current_event.event_date if current_event else None,
            event_id=current_event.id if current_event else None,
            marketing_consent=marketing_consent,
            terms_version=TERMS_VERSION,
            terms_snapshot=terms_snapshot,
            liability_acknowledged=True,
            responsible_authority=True,
            responsible_accuracy=True,
            **adult,
        )
        waiver.participants = [Participant(**person) for person in people]
        db.session.add(waiver)
        if renewal:
            from waiver_renewals import utcnow
            db.session.flush()
            used=utcnow()
            claimed=WaiverRenewal.query.filter_by(id=renewal.id).filter(
                WaiverRenewal.used_at.is_(None),WaiverRenewal.revoked_at.is_(None),
                WaiverRenewal.expires_at > used).update({'used_at':used,'renewed_waiver_id':waiver.id},synchronize_session=False)
            if claimed != 1:
                db.session.rollback()
                return jsonify(success=False,error='This renewal link has already been used or expired.'),409
        db.session.commit()
    except SQLAlchemyError:
        db.session.rollback()
        if till_reference:
            saved = Waiver.query.filter_by(waiver_reference=till_reference).first()
            if saved:
                return waiver_success(saved, from_till=True, deliver=False)
        return jsonify({
            "success": False,
            "error": "The waiver could not be saved. Please try again."
        }), 500

    return waiver_success(waiver, from_till=bool(till_reference))


def waiver_success(waiver, *, from_till, deliver=True):
    from face_paint_allergies import waiver_review_level
    participant_names = ', '.join(f'{person.first_name} {person.last_name}' for person in waiver.participants)
    confirmation_subject = f'CL Paints Waiver Confirmation - {waiver.public_reference}'

    social_visit_note = ('\nBring this reference to future public events. Tell staff about any changes to the participants, their health or allergies, or consent before being painted.\n'
                         if waiver.event_name == SOCIAL_WAIVER_NAME and waiver.event_id is None and waiver.event_date is None else '')
    confirmation_body = f"""
Hello {waiver.responsible_first_name},

Thank you for completing your CL Paints waiver.

Waiver Reference: {waiver.public_reference}
Event: {waiver.event_name}
People Covered: {participant_names}
Date Completed: {waiver.signed_date.strftime('%d/%m/%Y')}
Valid Until: {waiver.expiry_date.strftime('%d/%m/%Y')}

This waiver remains valid for 12 months from the date completed, subject to the information provided remaining accurate.

Please keep this email for your records.
{social_visit_note}
CL Paints
Bringing colour to life, one face at a time!
www.clpaints.com
info@clpaints.com
"""

    if deliver:
        try:
            send_portal_email({
                "from": "CL Paints <info@clpaints.com>",
                "to": [waiver.responsible_email],
                "subject": confirmation_subject,
                "text": confirmation_body
            })
        except Exception as email_error:
            print("Waiver confirmation email failed:", email_error)

    result = {
        "success": True,
        "waiver_reference": waiver.public_reference,
        "legacy_waiver_reference": waiver.waiver_reference,
        "allergy_review": waiver_review_level(waiver.participants),
        "signed_date": waiver.signed_date.strftime('%d/%m/%Y'),
        "expiry_date": waiver.expiry_date.strftime('%d/%m/%Y'),
        "confirmation_subject": confirmation_subject,
        "confirmation_body": confirmation_body
    }
    if from_till:
        result['waiver_id'] = waiver.id
    response = jsonify(result)
    response.headers['Cache-Control'] = 'private, no-store'
    return response

@app.route("/admin/login", methods=["GET", "POST"])
def admin_login():
    return app.view_functions['pos_staff_login']()


@app.route("/admin/owner-login", methods=["GET", "POST"])
def admin_owner_login():
    if destination := passkey_signin_confirmation():
        return redirect(destination)
    error = 'Your admin session expired after 30 minutes without activity. Please sign in again.' if request.args.get('expired') else None
    token = session.setdefault('admin_login_csrf', secrets.token_urlsafe(32))
    credential = AdminCredential.query.order_by(AdminCredential.id.asc()).first()

    if request.method == "POST":
        try:
            login_allowed = app.extensions['admin_login_check']()
        except BadRequest:
            token = secrets.token_urlsafe(32)
            session['admin_login_csrf'] = token
            return render_template(
                'admin_login.html',
                error='Your sign-in form expired or your browser session changed. Please enter your password again. If this keeps happening, allow cookies for this site.',
                login_csrf=token,
            ), 400
        if not login_allowed:
            retry = app.extensions['admin_login_retry_seconds']()
            return render_template('admin_login.html', error='Too many failed sign-in attempts. Please wait before trying again.', login_csrf=token, retry_seconds=retry), 429, {'Retry-After': str(retry)}
        password = request.form.get("password", "")
        password_is_valid = (
            check_password_hash(credential.password_hash, password)
            if credential
            else bool(ADMIN_PASSWORD) and secrets.compare_digest(password, ADMIN_PASSWORD)
        )

        if not credential and not ADMIN_PASSWORD:
            error = "Admin password has not been configured."
        elif password_is_valid:
            app.extensions['admin_login_clear_attempts']()
            if os.getenv('ADMIN_EMAIL_VERIFICATION', '').lower() == 'true':
                if app.extensions['admin_start_verification']():
                    return redirect(url_for('admin_verify'))
                return render_template('admin_login.html', error='Admin verification could not be sent. Check the recovery email and Resend configuration.', login_csrf=token), 503
            session.clear()
            session["admin_authenticated"] = True
            session['admin_last_activity'] = datetime.utcnow().timestamp()
            session['admin_signed_in_at'] = session['admin_last_activity']
            return redirect(url_for("admin_dashboard"))
        else:
            app.extensions['admin_login_record_failure']()
            error = "Incorrect password."

    return render_template(
        "admin_login.html",
        error=error,
        login_csrf=token,
        reset_success=request.args.get("reset") == "success",
        retry_seconds=app.extensions['admin_login_retry_seconds'](),
    )


@app.route("/admin/password-reset", methods=["GET", "POST"])
def admin_password_reset_request():
    recovery_email = get_business_settings()["recovery_email"]
    recovery_configured = bool(recovery_email and RESEND_API_KEY)
    requested = False

    if request.method == "POST":
        requested = True
        submitted_email = request.form.get("email", "").strip()
        try:
            normalized_email = validate_email(
                submitted_email,
                check_deliverability=False,
            ).normalized.lower()
            configured_email = validate_email(
                recovery_email,
                check_deliverability=False,
            ).normalized.lower() if recovery_email else ""
        except EmailNotValidError:
            normalized_email = ""
            configured_email = ""

        if recovery_configured and normalized_email and secrets.compare_digest(
            normalized_email,
            configured_email,
        ):
            now = datetime.now()
            recent_reset = AdminPasswordReset.query.filter(
                AdminPasswordReset.created_at >= now - timedelta(minutes=5)
            ).first()
            if recent_reset is None:
                raw_token = secrets.token_urlsafe(32)
                reset = AdminPasswordReset(
                    token_hash=hashlib.sha256(raw_token.encode("utf-8")).hexdigest(),
                    created_at=now,
                    expires_at=now + timedelta(minutes=30),
                )
                db.session.add(reset)
                db.session.commit()
                reset_url = url_for(
                    "admin_password_reset",
                    token=raw_token,
                    _external=True,
                )
                try:
                    send_portal_email({
                        "from": "CL Paints <info@clpaints.com>",
                        "to": [configured_email],
                        "subject": "Reset your CL Paints admin password",
                        "text": (
                            "A password reset was requested for the CL Paints admin account.\n\n"
                            f"Use this one-time link within 30 minutes:\n{reset_url}\n\n"
                            "If you did not request this, ignore this email."
                        ),
                    }, security=True)
                except Exception as email_error:
                    reset.used_at = datetime.now()
                    db.session.commit()
                    print("Admin password reset email failed:", email_error)

    return render_template(
        "admin_password_reset_request.html",
        requested=requested,
        recovery_configured=recovery_configured,
    )


@app.route("/admin/password-reset/<token>", methods=["GET", "POST"])
def admin_password_reset(token):
    token_hash = hashlib.sha256(token.encode("utf-8")).hexdigest()
    reset = AdminPasswordReset.query.filter_by(token_hash=token_hash).first()
    now = datetime.now()
    if reset is None or reset.used_at is not None or reset.expires_at <= now:
        return render_template(
            "admin_password_reset.html",
            invalid_link=True,
            error=None,
            token=None,
        ), 410

    error = None
    if request.method == "POST":
        password = request.form.get("password", "")
        confirmation = request.form.get("confirm_password", "")
        if len(password) < 12:
            error = "Choose a password with at least 12 characters."
        elif len(password) > 256:
            error = "Choose a shorter password."
        elif password != confirmation:
            error = "The passwords do not match."
        else:
            credential = AdminCredential.query.order_by(AdminCredential.id.asc()).first()
            if credential is None:
                credential = AdminCredential(password_hash=generate_password_hash(password))
                db.session.add(credential)
            else:
                credential.password_hash = generate_password_hash(password)
                credential.updated_at = now
            reset.used_at = now
            AdminPasswordReset.query.filter(
                AdminPasswordReset.id != reset.id,
                AdminPasswordReset.used_at.is_(None),
            ).update({AdminPasswordReset.used_at: now})
            db.session.commit()
            session.clear()
            return redirect(url_for("admin_owner_login", reset="success"))

    return render_template(
        "admin_password_reset.html",
        invalid_link=False,
        error=error,
        token=token,
    )


@app.get("/admin/logout")
def admin_logout():
    session.clear()
    return redirect(url_for("admin_login"))

def booking_local_now():
    from zoneinfo import ZoneInfo
    return datetime.now(ZoneInfo('Europe/London')).replace(tzinfo=None)


def latest_adult_birth_date(today):
    try:
        return today.replace(year=today.year - 18)
    except ValueError:  # The cutoff year may not have a 29 February.
        return today.replace(year=today.year - 18, day=28)


@app.post("/api/bookings/availability-check")
def booking_availability_check():
    data = request.get_json(silent=True) or {}
    if not isinstance(data, dict):
        return jsonify(success=False, error="Enter a valid event date and time."), 400
    try:
        event_date = datetime.strptime(data.get("date", ""), "%Y-%m-%d").date()
        requested_start = datetime.strptime(data.get("start_time", ""), "%H:%M").time()
        requested_finish = datetime.strptime(data.get("finish_time", ""), "%H:%M").time()
    except (TypeError, ValueError):
        return jsonify(success=False, error="Enter a valid event date and time."), 400

    now = booking_local_now()
    if event_date < now.date():
        return jsonify(success=False, error="Choose a future event date."), 400
    if requested_finish <= requested_start:
        return jsonify(success=False, error="Finish time must be after start time."), 400

    start = datetime.combine(event_date, requested_start)
    finish = datetime.combine(event_date, requested_finish)
    if start <= now:
        return jsonify(success=False, error="That start time has already passed. Choose a later time."), 400
    account = get_current_client()
    intervals = app.extensions['booking_slot_reservations']()

    def available(candidate_start, candidate_finish):
        return not any(candidate_start < end and candidate_finish > begin for begin, end in intervals) and not (
            app.extensions['blocked_booking_time'](candidate_start, candidate_finish, account.id if account else None))

    if available(start, finish):
        return jsonify(success=True, available=True, message="This date and time is available. You can request to book it now. Your booking is only secured once the booking form is completed, all applicable payment requirements are met and CL Paints issues confirmation.")
    blocked = app.extensions['blocked_booking_time'](start, finish, account.id if account else None)

    alternatives = []
    nearby_dates = (1440, -1440, 2880, -2880)
    offsets = nearby_dates if data.get('preserve_times') is True else (30, -30, 60, -60, 90, -90, 120, -120, *nearby_dates)
    for offset in offsets:
        shift = timedelta(minutes=offset)
        try:
            candidate_start, candidate_finish = start + shift, finish + shift
        except OverflowError:
            continue
        expected_date = event_date if abs(offset) < 1440 else candidate_start.date()
        if (candidate_start < now or candidate_start.date() != expected_date or candidate_finish.date() != expected_date
                or not available(candidate_start, candidate_finish)):
            continue
        alternatives.append(dict(date=expected_date.isoformat(), start_time=candidate_start.strftime('%H:%M'),
                                 finish_time=candidate_finish.strftime('%H:%M')))
        if len(alternatives) == 3:
            break
    message = "This date and time is unavailable. Please choose another date or time."
    if blocked:
        message = "This date and time is unavailable. Try another date or time. Please contact us if none suit."
    return jsonify(success=True, available=False, message=message,
                   alternatives=alternatives)


def booking_code_is_valid(code):
    from rewards import fetch_one, parse_date
    if db.session.get(ReferralCodeUse, code) is not None or Booking.query.filter_by(promo_code=code).first() is not None:
        return False
    referral = fetch_one("SELECT * FROM referrals WHERE code = :code", {"code": code})
    if referral:
        return (referral["status"] == "active"
                and parse_date(referral["original_event_date"]) <= datetime.now().date()
                <= parse_date(referral["expires_date"]))
    return False


def claim_booking_code(code):
    # The unique key arbitrates concurrent submissions; the claim commits with the booking.
    if not booking_code_is_valid(code):
        raise ValueError("Code invalid. It has already been used, is expired or is unavailable.")
    try:
        db.session.add(ReferralCodeUse(code=code))
        db.session.flush()
    except IntegrityError:
        db.session.rollback()
        raise ValueError("Code invalid. This referral code has already been used.") from None


def notify_booking_referral_claim(booking):
    app.extensions['client_reward_code_notice'](
        booking.promo_code,
        f'Referral code {booking.promo_code} has been used in a booking request. A reward is earned after the qualifying event is attended and confirmed by CL Paints.')


@app.post("/api/referrals/verify")
def verify_referral_code():
    data = request.get_json(silent=True)
    if not isinstance(data, dict) or not isinstance(data.get("code", ""), str):
        return jsonify({"status": "invalid", "message": "Enter a valid referral code."}), 400
    code = data.get("code", "").strip()
    if not code:
        return jsonify({"status": "empty", "message": "Enter a referral code."}), 400
    if not booking_code_is_valid(code):
        return jsonify({"status": "invalid", "message": "Code invalid. Check the code and try again; used, expired or already processed codes cannot be used."})
    return jsonify({"status": "valid", "message": "Code confirmed. It will be recorded with your booking."})


@app.get("/admin/rewards")
@admin_required
def admin_rewards():
    return redirect(url_for("rewards.dashboard"))


def send_booking_request_confirmation(booking):
    from booking_rewards import reward_discount

    events = booking_original_schedule(booking)

    lines = [
        f"Booking request {booking.public_reference}",
        "Status: Under Review",
        "",
        "We have received your booking request. The request is under review, and CL Paints will contact you after checking the details.",
        "",
        "CLIENT DETAILS",
        f"Name: {booking.title + ' ' if booking.title else ''}{booking.first_name} {booking.last_name}",
        f"Client type: {booking.client_type.title()}",
        *([f"Business name: {booking.business_name}"] if booking.business_name else []),
        f"Job title: {booking.job_title or 'Not provided'}",
        f"Date of birth: {booking.date_of_birth.strftime('%d/%m/%Y') if booking.date_of_birth else 'Not provided'}",
        f"18 or over confirmed: {'Yes' if booking.is_over_18 else 'No'}",
        f"Address: {booking.client_address}",
        f"Phone: {booking.phone}",
        f"Email: {booking.email}",
        "",
        "EVENT DETAILS",
    ]

    for index, event in enumerate(events, start=1):
        lines.extend([
            f"Event day {index}",
            f"Date: {event.get('date', '')}",
            f"Time: {event.get('start_time', '')} to {event.get('finish_time', '')}",
            f"Duration: {event.get('duration_hours', '')} hours",
            f"Address: {event.get('event_address', '')}",
            f"Event type: {event.get('event_type', '')}",
            f"Theme: {event.get('theme', '')}",
            f"Expected attendees: {event.get('expected_attendees') if event.get('expected_attendees') is not None else 'Not provided'}",
            f"Event setting: {event.get('publicity_type', '')}",
            f"Painting location: {event.get('location_type', '')}",
            f"Who pays for face painting: {event.get('charge_type', '')}",
            f"Proposed revenue share to organiser: {str(event['revenue_share_percent']) + '%' if event.get('revenue_share_percent') else 'Not applicable'}",
            f"CL Paints pitch fee: {'Yes' if event.get('pitch_fee_required') else 'No'}",
            f"Pitch fee payable by CL Paints (excluded from client cost): {'£' + str(event['pitch_fee_amount']) if event.get('pitch_fee_amount') is not None else 'Not applicable or not recorded'}",
            f"Estimated event cost: £{Decimal(event.get('estimated_cost') or 0):.2f}",
            f"Christmas and Easter celebrated: {event.get('celebrates_christmas_easter') or 'Not provided'}",
            f"Additional information: {event.get('additional_info') or 'None'}",
            "",
        ])

    discount = reward_discount(booking)
    if discount:
        lines.append(f"30-minute referral reward: £{discount:.2f} off the face-painting charge.")
    lines.extend([
        "PAYMENT AND TOTALS",
        f"Estimated event subtotal: £{Decimal(booking.total_event_cost or 0):.2f}",
        f"Preferred payment arrangement: {booking.payment_preference}",
        f"Referral code: {booking.promo_code or 'None'}",
        "Travel charges are not included in this estimate and will be calculated by CL Paints during review.",
        "No payment has been taken and this request is not yet a confirmed booking.",
        "",
        "LIABILITY AND AGREEMENT",
        f"Liability statement acknowledged: {'Yes' if booking.liability_acknowledged else 'No'}",
        f"Booking terms accepted: {'Yes' if booking.liability_acknowledged else 'No - awaiting client agreement'} (version {booking.terms_version})",
        f"Client signature: {booking.signature}",
        "",
        "CL Paints",
        "info@clpaints.com",
    ])

    from native_form_records import confirmation
    seasonal = schedule_data.get('seasonal_form') if 'schedule_data' in locals() else None
    custom = confirmation(seasonal.get('snapshot', {}).get('settings', {}), booking.first_name, seasonal.get('title', ''), booking.public_reference) if seasonal else {}
    if custom.get('email_body'): lines = [custom['email_body'], ''] + lines
    try:
        send_portal_email({
            "from": "CL Paints <info@clpaints.com>",
            "to": [booking.email],
            "subject": custom.get('email_subject') or f"Booking request received - {booking.public_reference} (Under Review)",
            "text": "\n".join(lines),
        })
        return True
    except Exception as email_error:
        print("Booking acknowledgement email failed:", email_error)
        return False


@app.route("/booking", methods=["GET", "POST"])
def booking_request():
    from booking_edit import version as booking_version
    from staff_permissions import admin_session
    on_behalf = request.endpoint == 'admin_booking_on_behalf' and admin_session()
    enquiry = None
    planning_entry = None
    if on_behalf and request.args.get('planning_id'):
        if session.get('pos_staff_id') and not all(app.extensions['pos_access'].allowed(endpoint) for endpoint in ('admin_calendar','admin_clients')):
            abort(403)
        if request.args.get('enquiry_id'):abort(400)
        planning_entry=app.extensions['availability_block_model'].query.filter_by(id=request.args.get('planning_id',type=int)).with_for_update().first_or_404()
        if not planning_entry.planning:abort(404)
        if planning_entry.converted_booking_id:
            return redirect(url_for('admin_booking_detail',booking_id=planning_entry.converted_booking_id))
    if on_behalf and request.args.get('enquiry_id'):
        if session.get('pos_staff_id') and not app.extensions['pos_access'].allowed('communications_public_enquiry'):
            abort(403)
        enquiry_id = request.args.get('enquiry_id', type=int)
        enquiry = website_enquiry_models[0].query.filter_by(id=enquiry_id).with_for_update().first_or_404()
        if enquiry.booking_id:
            flash('A booking is already linked to this enquiry.', 'success')
            return redirect(url_for('admin_booking_detail', booking_id=enquiry.booking_id))
    editing_booking = None
    if request.endpoint == 'client_edit_booking':
        account = get_current_client()
        if not account:
            remember_passkey_return('client')
            return redirect(url_for('client.login'))
        if request.method=='POST':app.extensions['lock_booking_slots'](request.view_args['booking_id'])
        editing_booking = Booking.query.filter(
            Booking.id == request.view_args['booking_id'],
            db.func.lower(db.func.trim(Booking.email)) == account.email.strip().lower()
        ).with_for_update().first_or_404()
        if editing_booking.status not in ('Under Review', 'Awaiting Payment'):
            abort(409)
    from booking_on_behalf import pending_agreement
    can_enter_referral = not on_behalf and (
        editing_booking is None or (pending_agreement(editing_booking) and not editing_booking.promo_code))
    from native_forms import available as native_available, answers as native_answers, design_uploads
    from native_form_records import read_form_files, upload_names, confirmation
    NativeForm = native_form_models[0]
    seasonal_id = None if editing_booking else (request.form.get('seasonal_id', type=int) if request.method == 'POST' else request.args.get('seasonal', type=int))
    seasonal_form = db.session.get(NativeForm, seasonal_id) if seasonal_id else None
    if seasonal_id and (not seasonal_form or seasonal_form.kind != 'booking' or not native_available(seasonal_form)):
        abort(404)
    workflow_options = app.extensions['form_workflows']['options'](seasonal_form)
    if request.method=='GET' and seasonal_form and app.extensions['form_workflows']['full'](seasonal_form):
        if workflow_options.get('waitlist_enabled')=='yes':return redirect(url_for('form_waiting_list',form_id=seasonal_form.id))
        abort(404)
    if request.method=='GET' and seasonal_form:
        app.extensions['form_workflows']['track'](seasonal_form);db.session.commit()
    settings = get_business_settings()
    pricing_rules = {key: settings[key] for key in ['hourly_rate', 'minimum_hours', 'max_event_dates', 'free_miles', 'mile_rate', 'travel_cap']}
    offer = app.extensions['active_hourly_discount'](pricing_rules['hourly_rate'])
    if offer:
        pricing_rules.update(hourly_rate=offer['hourly_rate'], promotion=offer)
    saved_schedule = json.loads(editing_booking.event_schedule or '{}') if editing_booking else {}
    if isinstance(saved_schedule, dict):
        pricing_rules.update(saved_schedule.get('pricing_rules', {}))
    saved_booking_intake = saved_schedule.get('intake_options', {}) if isinstance(saved_schedule, dict) else {}
    portal_account = None if on_behalf else get_current_client()
    draft_allowed = bool(portal_account and request.endpoint == 'booking_request' and not seasonal_form
                         and not getattr(g, 'private_booking', None))
    draft_key = request.form.get('draft_key') if request.method == 'POST' else request.args.get('resume')
    draft_version = request.form.get('draft_version', type=int) if request.method == 'POST' else 0
    saved_draft = None
    if draft_key and not draft_allowed:
        if request.method == 'GET' and not portal_account:
            remember_passkey_return('client')
            return redirect(url_for('client.login'))
        abort(403)
    if draft_allowed:
        session.setdefault('client_csrf', secrets.token_urlsafe(32))
        if draft_key and request.method == 'GET':
            saved_draft = app.extensions['booking_drafts'].find(portal_account.id, draft_key)
            draft_version = saved_draft.version
        elif not draft_key:
            draft_key, draft_version = secrets.token_urlsafe(24), 0
    reward_client = portal_account if not getattr(g, 'private_booking', None) else None
    Voucher = db._giveaway_voucher
    existing_prize = bool(editing_booking and isinstance(saved_schedule, dict) and saved_schedule.get('giveaway_prize'))
    winner_vouchers = []
    if reward_client and not editing_booking and not seasonal_form and request.method == 'GET':
        winner_vouchers = Voucher.query.filter_by(client_id=reward_client.id, booking_id=None).all()
    booking_account = None
    if on_behalf and 'client_id' in request.args:
        client_id = request.args.get('client_id', type=int)
        if client_id is None:
            abort(404)
        booking_account = db.get_or_404(ClientAccount, client_id)
        if enquiry and booking_account.email.strip().casefold() != enquiry.email.strip().casefold():
            abort(400, 'The selected client account does not match this enquiry.')
    if planning_entry and planning_entry.client_id:
        if booking_account and booking_account.id!=planning_entry.client_id:abort(400)
        booking_account=db.get_or_404(ClientAccount,planning_entry.client_id)
        if booking_account.email.strip().casefold()!=planning_entry.contact_email.strip().casefold():abort(400,'The linked account email has changed. Review the calendar entry.')
    if enquiry and not booking_account:
        booking_account = ClientAccount.query.filter(db.func.lower(ClientAccount.email) == enquiry.email.strip().lower()).first()
    prefill_account = booking_account or portal_account
    if on_behalf:
        session.setdefault('client_csrf', secrets.token_urlsafe(32))
    if (portal_account or on_behalf) and request.method == 'POST':
        import hmac
        if not session.get('client_csrf') or not hmac.compare_digest(session['client_csrf'], request.form.get('csrf_token', '')):
            abort(400)
    form_data = request.form if request.method == "POST" else ({
        'first_name': prefill_account.first_name, 'last_name': prefill_account.last_name,
        'email': prefill_account.email, 'phone': prefill_account.phone,
        'client_address': prefill_account.address,
    } if prefill_account else {})
    if request.method == 'GET' and prefill_account:
        from client_addresses import booking_prefill
        billing = db.session.get(ClientBillingAddress, prefill_account.id)
        previous_bookings = Booking.query.filter(
            db.func.lower(db.func.trim(Booking.email)) == prefill_account.email.strip().lower()
        ).order_by(Booking.submitted_at.desc(), Booking.id.desc()).all()
        form_data = booking_prefill(prefill_account, billing, previous_bookings=previous_bookings)
        repeat_id = request.args.get('repeat', type=int)
        if repeat_id and portal_account:
            form_data.update(app.extensions['repeat_booking_details'](portal_account, repeat_id))
    elif request.method == 'GET' and request.args.get('repeat'):
        remember_passkey_return('client')
        return redirect(url_for('client.login'))
    if planning_entry and request.method=='GET':
        if not booking_account:
            given,_,surname=(planning_entry.contact_name or '').partition(' ')
            form_data.update(first_name=given,last_name=surname,email=planning_entry.contact_email)
        if planning_entry.starts_at.date()==planning_entry.ends_at.date():
            form_data['single_date']='yes'
            form_data['event_schedule']=json.dumps({'events':[dict(date=planning_entry.starts_at.date().isoformat(),
                start_time=planning_entry.starts_at.strftime('%H:%M'),finish_time=planning_entry.ends_at.strftime('%H:%M'))]})
    if request.method == 'GET' and request.args.get('preferred_date') and not request.args.get('repeat'):
        try:
            date = datetime.strptime(request.args['preferred_date'], '%Y-%m-%d').date()
            start = datetime.strptime(request.args.get('preferred_start',''), '%H:%M').time()
            finish = datetime.strptime(request.args.get('preferred_finish',''), '%H:%M').time()
            if finish <= start: raise ValueError()
            form_data['single_date'] = 'yes'
            form_data['event_schedule'] = json.dumps({'events': [dict(date=date.isoformat(), start_time=start.strftime('%H:%M'), finish_time=finish.strftime('%H:%M'), event_type=request.args.get('preferred_type','')[:150], event_address=request.args.get('preferred_address','')[:1000])]})
        except (ValueError, TypeError):
            pass
    if editing_booking and request.method == 'GET':
        from client_booking_edit import form_values
        form_data = form_values(editing_booking, booking_original_schedule)
    if request.method == 'GET' and enquiry:
        if not booking_account:
            names = enquiry.name.split(maxsplit=1)
            form_data.update(first_name=names[0] if names else '', last_name=names[1] if len(names) > 1 else '', email=enquiry.email)
        form_data.update(single_date='yes', event_schedule=json.dumps({'events': [dict(
            date=enquiry.event_date.isoformat() if enquiry.event_date else '', event_address=enquiry.venue or '')]}))
    elif (request.method == 'GET' and not editing_booking and not on_behalf and not seasonal_form
          and not request.args.get('repeat') and request.args.get('service') in ('private', 'public')):
        public = request.args['service'] == 'public'
        schedule = json.loads(form_data.get('event_schedule') or '{"events":[{}]}')
        schedule['events'][0].update(publicity_type='Public' if public else 'Private',
                                     charge_type='Customers' if public else 'Client')
        form_data['event_schedule'] = json.dumps(schedule)
    if winner_vouchers:
        prize_id = request.args.get('giveaway', type=int)
        form_data['giveaway_code'] = next((item.code for item in winner_vouchers if item.form_id == prize_id), '')
    if saved_draft:
        from werkzeug.datastructures import MultiDict
        saved = saved_draft.values
        fields = dict(form_data, **saved['fields'], event_schedule=json.dumps(saved['schedule']))
        form_data = MultiDict(fields)
    error = None

    if request.method == "POST":
        try:
            if editing_booking:
                if request.form.get('booking_version') != booking_version(editing_booking):
                    raise ValueError('This booking changed while you were editing. Reopen the editor to review the latest details.')
            else:
                app.extensions['form_workflows']['guard']()
            request_type = request.form.get("request_type", "")
            seasonal_field_uploads = read_form_files(seasonal_form, request.files) if seasonal_form else []
            seasonal_answers = native_answers(seasonal_form, request.form, upload_names(seasonal_field_uploads)) if seasonal_form else {}
            seasonal_uploads = design_uploads(request.files.getlist('design_images')) if seasonal_form else []
            if seasonal_form and seasonal_form.terms and request.form.get('seasonal_agree') != 'yes':
                raise ValueError('Accept the seasonal booking information to continue.')
            if request_type != "booking":
                raise ValueError("Use the quick availability checker for availability requests.")

            client_type = request.form.get("client_type", "")
            business_name = request.form.get("business_name", "").strip()
            first_name = request.form.get("first_name", "").strip()
            last_name = request.form.get("last_name", "").strip()
            email = prefill_account.email if prefill_account else request.form.get("email", "").strip()
            phone = request.form.get("phone", "").strip()
            client_address = format_address(read_address(request.form))
            job_title = request.form.get("job_title", "").strip()
            signature = request.form.get("signature", "").strip()
            if on_behalf:
                signature = ''
                if request.form.get('admin_authority') != 'yes':
                    raise ValueError('Confirm you are authorised to enter this booking on behalf of the client.')

            if client_type not in {"individual", "business"}:
                raise ValueError("Choose whether you are a private individual or a business.")
            if client_type == "business" and not business_name:
                raise ValueError("Enter the business name for the business booking.")
            if len(business_name) > 200:
                raise ValueError("Enter a business name of 200 characters or fewer.")
            if client_type == "business" and not job_title:
                raise ValueError("Enter your job title for the business booking.")
            if not all((first_name, last_name, email, phone, client_address)) or (not on_behalf and not signature):
                raise ValueError("Complete all required client details.")

            try:
                email = validate_email(email, check_deliverability=False).normalized
            except EmailNotValidError:
                raise ValueError("Enter a valid email address.")
            if planning_entry and email.casefold()!=planning_entry.contact_email.casefold():
                raise ValueError("The email must match the calendar entry. Update the entry first if needed.")

            try:
                parsed_phone = phonenumbers.parse(phone, "GB")
            except phonenumbers.NumberParseException:
                raise ValueError("Enter a valid phone number, including its country code if needed.")
            if not phonenumbers.is_valid_number(parsed_phone):
                raise ValueError("Enter a valid phone number.")

            from booking_birth_dates import birth_date
            date_of_birth = birth_date(request.form.get('date_of_birth', ''), client_type)

            if not on_behalf and request.form.get("is_over_18") != "yes":
                raise ValueError("The person making the booking must confirm they are 18 or over.")
            now = booking_local_now()
            if date_of_birth and date_of_birth > latest_adult_birth_date(now.date()):
                raise ValueError("The person making the booking must be aged 18 or over.")

            try:
                submitted_schedule = json.loads(request.form.get("event_schedule", ""))
            except ValueError:
                submitted_schedule = None
            if isinstance(submitted_schedule, dict):
                submitted_events = submitted_schedule.get("events", [])
                all_dates_same_details = bool(submitted_schedule.get("same_details"))
            else:
                submitted_events = []
                all_dates_same_details = False
            if not isinstance(submitted_events, list) or any(not isinstance(day, dict) for day in submitted_events):
                raise ValueError('Enter a valid event schedule.')
            if not submitted_events:
                submitted_events = [{
                    "date": request.form.get("event_date", ""),
                    "start_time": request.form.get("start_time", ""),
                    "finish_time": request.form.get("finish_time", ""),
                    "event_address": request.form.get("event_address", ""),
                    "event_type": request.form.get("event_type", ""),
                    "theme": request.form.get("theme", ""),
                    "pitch_fee_required": request.form.get("pitch_fee_required", ""),
                    "pitch_fee_amount": request.form.get("pitch_fee_amount", ""),
                }]

            single_date = request.form.get("single_date", "")
            if single_date not in {"yes", "no"}:
                raise ValueError("Choose whether this booking is for one or multiple dates.")
            if len(submitted_events) > int(pricing_rules["max_event_dates"]):
                raise ValueError(f"A booking can include up to {pricing_rules['max_event_dates']} event dates.")
            if (single_date == "yes" and len(submitted_events) != 1) or (single_date == "no" and len(submitted_events) < 2):
                raise ValueError("The selected number of dates does not match your event schedule.")

            normalized_schedule = []
            total_event_cost = Decimal("0.00")
            for day_number, event_item in enumerate(submitted_events, start=1):
                try:
                    event_date = datetime.strptime(event_item.get("date", ""), "%Y-%m-%d").date()
                    start_time = datetime.strptime(event_item.get("start_time", ""), "%H:%M")
                    finish_time = datetime.strptime(event_item.get("finish_time", ""), "%H:%M")
                except (TypeError, ValueError):
                    raise ValueError(f"Enter a valid date and start and finish times for event day {day_number}.")
                if event_date < now.date():
                    raise ValueError(f"Choose a future date for event day {day_number}.")
                if finish_time <= start_time:
                    raise ValueError(f"Finish time must be after start time for event day {day_number}.")
                event_start = datetime.combine(event_date, start_time.time())
                if event_start <= now:
                    raise ValueError(f"The start time for event day {day_number} has already passed. Choose a later time.")
                calendar_client = booking_account if on_behalf else reward_client
                event_finish=datetime.combine(event_date,finish_time.time())
                if app.extensions['blocked_booking_time'](event_start,event_finish,calendar_client.id if calendar_client else None):
                    raise ValueError(f'Event day {day_number} is unavailable. Choose another date or time.')
                if not on_behalf and app.extensions['booking_slot_reserved'](event_start,event_finish,editing_booking.id if editing_booking else None):
                    raise ValueError(f'Event day {day_number} is no longer available. Choose another date or time.')
                duration_hours = Decimal(str((finish_time - start_time).total_seconds())) / Decimal("3600")
                if duration_hours < Decimal(pricing_rules["minimum_hours"]):
                    raise ValueError(f"Event day {day_number} must be at least {pricing_rules['minimum_hours']} hours long.")
                event_address = str(event_item.get("event_address", "")).strip()
                event_type = str(event_item.get("event_type", "")).strip()
                theme = str(event_item.get("theme", "")).strip()
                pitch_value = str(event_item.get("pitch_fee_required", "")).lower()
                publicity_type = str(event_item.get("publicity_type", ""))
                location_type = str(event_item.get("location_type", ""))
                charge_type = str(event_item.get("charge_type", ""))
                if pitch_value not in {"yes", "no"}:
                    raise ValueError(f"Choose the pitch-fee option for event day {day_number}.")
                if not all((event_address, event_type, theme)):
                    raise ValueError(f"Complete the address, event type, and theme for event day {day_number}.")
                if publicity_type not in {"Public", "Private"}:
                    raise ValueError(f"Choose the event setting for event day {day_number}.")
                if location_type not in {"Indoors", "Outdoors"}:
                    raise ValueError(f"Choose the painting location for event day {day_number}.")
                if charge_type not in {"Client", "Customers", "Revenue sharing"}:
                    raise ValueError(f"Choose who pays for event day {day_number}.")
                revenue_share_percent = None
                if charge_type == 'Revenue sharing':
                    share = str(event_item.get('revenue_share_percent', ''))
                    if share not in {'5', '10', '15', '20', '25'}:
                        raise ValueError(f'Choose a revenue share of 5%, 10%, 15%, 20% or 25% for event day {day_number}.')
                    revenue_share_percent = int(share)
                attendees_raw = str(event_item.get("expected_attendees", "")).strip()
                try:
                    expected_attendees = int(attendees_raw) if attendees_raw else None
                except ValueError:
                    raise ValueError(f"Enter a valid attendee count for event day {day_number}.")
                if expected_attendees is not None and expected_attendees < 0:
                    raise ValueError(f"Attendee count cannot be negative for event day {day_number}.")
                celebrates = str(event_item.get("celebrates_christmas_easter", "")) if publicity_type == "Private" else ""
                if celebrates not in {"", "yes", "no"}:
                    raise ValueError(f"Choose the holiday preference for event day {day_number}.")
                pitch_fee_required = pitch_value == "yes"
                pitch_fee_amount = None
                if pitch_fee_required:
                    try:
                        pitch_fee_amount = Decimal(str(event_item.get("pitch_fee_amount", "")))
                    except InvalidOperation:
                        raise ValueError(f"Enter a valid pitch fee for event day {day_number}.")
                    if not pitch_fee_amount.is_finite() or pitch_fee_amount < 0 or pitch_fee_amount > Decimal("999999.99"):
                        raise ValueError(f"Enter a pitch fee between £0 and £999,999.99 for event day {day_number}.")
                    if pitch_fee_amount != pitch_fee_amount.quantize(Decimal("0.01")):
                        raise ValueError(f"Enter the pitch fee with no more than two decimal places for event day {day_number}.")
                day_cost = Decimal("0.00") if pitch_fee_required or charge_type in {'Revenue sharing', 'Customers'} else (duration_hours * Decimal(pricing_rules["hourly_rate"])).quantize(Decimal("0.01"))
                total_event_cost += day_cost
                normalized_schedule.append({
                    "date": event_date.isoformat(),
                    "start_time": start_time.strftime("%H:%M"),
                    "finish_time": finish_time.strftime("%H:%M"),
                    "duration_hours": str(duration_hours.normalize()),
                    "event_address": event_address,
                    "event_type": event_type,
                    "theme": theme,
                    "pitch_fee_required": pitch_fee_required,
                    "pitch_fee_amount": str(pitch_fee_amount.quantize(Decimal("0.01"))) if pitch_fee_amount is not None else None,
                    "expected_attendees": expected_attendees,
                    "publicity_type": publicity_type,
                    "location_type": location_type,
                    "charge_type": charge_type,
                    "revenue_share_percent": revenue_share_percent,
                    "celebrates_christmas_easter": celebrates or None,
                    "additional_info": str(event_item.get("additional_info", "")).strip() or None,
                    "estimated_cost": str(day_cost),
                })

            from booking_pricing import apply_giveaway_prize, apply_half_hour_reward
            from booking_rewards import reward_discount
            from form_workflows import booking_options
            possible_duplicates = app.extensions['form_workflows']['booking_check'](seasonal_form, normalized_schedule, email)
            total_event_cost, intake_options = booking_options(
                workflow_options, request.form, normalized_schedule, total_event_cost,
                saved_intake=saved_booking_intake)
            intake_options['possible_duplicates'] = possible_duplicates
            source = booking_source(saved_booking_intake.get('booking_source') if editing_booking else
                                    request.form.get('booking_source') if not on_behalf else None)
            if source:
                intake_options['booking_source'] = source
                detail = booking_source_detail(source, saved_booking_intake.get('booking_source_detail') if editing_booking
                                               else request.form.get('booking_source_detail'))
                if detail:
                    intake_options['booking_source_detail'] = detail
            existing_reward = bool(editing_booking and reward_discount(editing_booking))
            requested_reward = request.form.get('use_booking_reward') == 'yes' and not existing_reward
            giveaway_code = request.form.get('giveaway_code', '').strip().upper()
            voucher = None
            if giveaway_code:
                if not reward_client or editing_booking or seasonal_form or len(giveaway_code) > 40:
                    raise ValueError('Use your winner code while signed in on the standard booking form.')
                form_id = db.session.query(Voucher.form_id).filter_by(code=giveaway_code, client_id=reward_client.id).scalar()
                if form_id is None:
                    raise ValueError('This winner code is unavailable for your account.')
                draw = db._giveaway_draw.query.filter_by(form_id=form_id).with_for_update().first()
                voucher = db.session.get(Voucher, form_id, populate_existing=True)
                if (not draw or draw.client_id != reward_client.id or not draw.claimed_at or not voucher
                        or voucher.code != giveaway_code or voucher.booking_id is not None):
                    raise ValueError('This winner code is no longer available.')
            if existing_prize or voucher:
                if existing_reward or requested_reward:
                    raise ValueError('Choose either the giveaway prize or the referral reward for this booking.')
                total_event_cost -= apply_giveaway_prize(normalized_schedule, pricing_rules['hourly_rate'])
            if requested_reward and not reward_client:
                raise ValueError('Sign in to your client account to use your earned reward.')
            if existing_reward or requested_reward:
                discount = apply_half_hour_reward(normalized_schedule, pricing_rules['hourly_rate'], intake_options.get('package'))
                if not discount:
                    raise ValueError('The 30-minute reward applies to a private booking with a face-painting charge.')
                total_event_cost -= discount
            payment_preference = request.form.get("payment_preference", "")
            from payment_workflow import NO_PAYMENT_REQUIRED, validate_payment_preference
            payment_total = total_event_cost + (editing_booking.travel_charge if editing_booking else Decimal(0))
            if not on_behalf and payment_total == 0:
                payment_preference = NO_PAYMENT_REQUIRED
            validate_payment_preference(payment_preference, payment_total)
            if not on_behalf and request.form.get("liability_acknowledged") != "yes":
                raise ValueError("Read and acknowledge the liability statement.")
            if not on_behalf and request.form.get("terms_accepted") != "yes":
                raise ValueError("Accept the booking terms and conditions to continue.")
            if not on_behalf and request.form.get('booking_terms_version') and request.form['booking_terms_version'] != app.jinja_env.globals['booking_terms_version']():
                raise ValueError('The booking terms changed while you were completing the form. Read the updated terms and submit again.')

            claimed_referral = request.form.get("promo_code", "").strip() if can_enter_referral else ''
            promo_code = editing_booking.promo_code if editing_booking else None
            referral_verified = editing_booking.referral_verified if editing_booking else None
            if claimed_referral:
                claim_booking_code(claimed_referral)
                promo_code = claimed_referral
                referral_verified = True

            first_event = normalized_schedule[0]
            booking = Booking(
                request_type=request_type,
                client_type=client_type,
                business_name=business_name or None,
                title=request.form.get("title", "").strip() or None,
                job_title=job_title or None,
                first_name=first_name,
                last_name=last_name,
                date_of_birth=date_of_birth,
                is_over_18=not on_behalf,
                ethnicity='Not provided',
                religion='Not provided',
                client_address=client_address,
                phone=phone,
                email=email,
                event_date=datetime.strptime(first_event["date"], "%Y-%m-%d").date(),
                single_date=single_date == "yes",
                additional_event_dates=", ".join(item["date"] for item in normalized_schedule[1:]) or None,
                event_schedule=json.dumps({
                    "pricing_rules": pricing_rules,
                    "booking_legal": app.extensions['booking_terms_snapshot']() if not on_behalf else None,
                    "intake_options": intake_options,
                    "seasonal_form": {'id': seasonal_form.id, 'title': seasonal_form.title, 'terms': seasonal_form.terms, 'answers': seasonal_answers, 'snapshot': app.extensions['native_form_records']['snapshot'](seasonal_form)} if seasonal_form else None,
                    "same_details": all_dates_same_details,
                    **({'booking_reward': True} if existing_reward or requested_reward else {}),
                    **({'giveaway_prize': True} if existing_prize or voucher else {}),
                    "on_behalf": {'created_by': ADMIN_EMAIL or 'CL Paints admin', 'created_at': datetime.utcnow().isoformat(), 'pending': True} if on_behalf else None,
                    "events": normalized_schedule,
                }),
                start_time=first_event["start_time"],
                finish_time=first_event["finish_time"],
                event_address=first_event["event_address"],
                publicity_type=first_event["publicity_type"],
                charge_type=first_event["charge_type"],
                location_type=first_event["location_type"],
                event_type=first_event["event_type"],
                theme=first_event["theme"],
                expected_attendees=first_event["expected_attendees"],
                celebrates_christmas_easter=(
                    first_event["celebrates_christmas_easter"] == "yes"
                    if first_event["celebrates_christmas_easter"]
                    else None
                ),
                additional_info=first_event["additional_info"],
                pitch_fee_required=first_event["pitch_fee_required"],
                payment_preference=payment_preference,
                promo_code=promo_code,
                referral_verified=referral_verified,
                signature=signature,
                liability_acknowledged=not on_behalf,
                terms_accepted_at=datetime.min if on_behalf else datetime.now(),
                terms_version='pending-client' if on_behalf else app.jinja_env.globals['booking_terms_version'](),
                total_event_cost=total_event_cost,
                status="Under Review",
            )
            if editing_booking:
                if app.extensions['booking_has_open_checkout'](editing_booking.id):
                    old_times=[(e['date'],e['start_time'],e['finish_time']) for e in booking_schedule_events(editing_booking)]
                    new_times=[(e['date'],e['start_time'],e['finish_time']) for e in normalized_schedule]
                    if old_times!=new_times:raise ValueError('A payment checkout is still open. Verify or close it before changing event dates.')
                from client_booking_edit import save_revision
                if requested_reward:
                    app.extensions['claim_booking_reward'](
                        reward_client.id, editing_booking, request.form.get('booking_reward_token', ''), discount)
                save_revision(app, db, editing_booking, booking, portal_account, BookingRequest,
                              ClientEnquiry, booking_original_schedule, read_address(request.form), settings)
                if claimed_referral:
                    notify_booking_referral_claim(editing_booking)
                return redirect(url_for('client.booking_detail', booking_id=editing_booking.id))
            if draft_allowed and request.form.get('draft_key'):
                app.extensions['booking_drafts'].consume(portal_account.id, draft_key, draft_version)
            db.session.add(booking)
            if voucher:
                db.session.flush()
                changed = Voucher.query.filter_by(form_id=voucher.form_id, code=giveaway_code, booking_id=None).update(
                    {Voucher.booking_id: booking.id})
                if changed != 1:
                    raise ValueError('This winner code is no longer available.')
            if requested_reward:
                app.extensions['claim_booking_reward'](
                    reward_client.id, booking, request.form.get('booking_reward_token', ''), discount)
            if seasonal_form:
                app.extensions['native_form_records']['record_booking'](seasonal_form, booking, seasonal_answers, seasonal_field_uploads)
                app.extensions['native_form_records']['clear_draft'](seasonal_form)
                app.extensions['form_workflows']['track'](seasonal_form,completed=True)
            if seasonal_uploads:
                db.session.flush()
                for upload in seasonal_uploads:
                    db.session.add(app.extensions['native_booking_media'](booking_id=booking.id,**upload))
            if on_behalf:
                db.session.flush()
                if enquiry:
                    linked = website_enquiry_models[0].query.filter_by(id=enquiry.id, booking_id=None).update(
                        {'booking_id': booking.id}, synchronize_session=False)
                    if linked != 1:
                        raise ValueError('This enquiry already has a linked booking. Open it from the enquiry.')
                if planning_entry:app.extensions['convert_planning_entry'](planning_entry,booking)
                app.extensions['booking_created_share_link'](booking)
            else:
                db.session.flush()
                app.extensions['stage_custom_email_rules']('booking', booking.id)
                app.extensions['emit_workflow_event']('booking', booking.id)
            db.session.commit()
            if seasonal_form:
                session['native_booking_confirmation'] = {'reference': booking.public_reference, 'message': confirmation(app.extensions['native_form_records']['settings'](seasonal_form), first_name, seasonal_form.title, booking.public_reference).get('confirmation_text', '')}
            if on_behalf:
                email_sent = app.extensions['client_booking_review_requested'](booking)
                return redirect(url_for('admin_share_booking', booking_id=booking.id, created='yes', status_email='sent' if email_sent else 'failed'))
            app.extensions['admin_booking_email'](booking, 'New booking request')
            email_sent = app.extensions['queue_booking_email'](booking, 'request')
            if claimed_referral:
                notify_booking_referral_claim(booking)
            if portal_account:
                return redirect(url_for('client.booking_detail', booking_id=booking.id, submitted='yes'))
            return redirect(url_for(
                "booking_request",
                submitted=booking.public_reference,
                email_sent="yes" if email_sent else "no",
            ))

        except ValueError as validation_error:
            db.session.rollback()
            error = str(validation_error)
        except SQLAlchemyError:
            db.session.rollback()
            error = "We could not save your request. Please try again."

    from booking_rewards import reward_discount
    applied_reward = reward_discount(editing_booking) if editing_booking else Decimal(0)
    if reward_client and not editing_booking and not seasonal_form and request.method == 'POST':
        winner_vouchers = Voucher.query.filter_by(client_id=reward_client.id, booking_id=None).all()
    reward_offer = app.extensions['booking_reward_offer'](reward_client.id) if reward_client and not applied_reward and not existing_prize else ''
    return render_template(
        "booking_form.html",
        error=error,
        form_data=form_data,
        latest_adult_birth_date=latest_adult_birth_date(booking_local_now().date()).isoformat(),
        seasonal_form=seasonal_form,
        workflow_options=workflow_options,
        seasonal_confirmation=session.get('native_booking_confirmation', {}).get('message', '') if session.get('native_booking_confirmation', {}).get('reference') == request.args.get('submitted') else '',
        submitted=request.args.get("submitted"),
        portal_account=portal_account,
        on_behalf=on_behalf,
        can_enter_referral=can_enter_referral,
        applied_reward=applied_reward,
        booking_reward_token=reward_offer,
        giveaway_codes=[item.code for item in winner_vouchers],
        giveaway_prize_applied=existing_prize,
        booking_form_hourly_rate=pricing_rules['hourly_rate'],
        saved_booking_intake=saved_booking_intake,
        booking_account=booking_account,
        source_website_enquiry=enquiry,source_planning_entry=planning_entry,
        draft_key=draft_key if draft_allowed else None,
        draft_version=draft_version,
        saved_draft=saved_draft,
        editing_booking=editing_booking,
        edit_version=(request.form.get('booking_version') if request.method == 'POST' else
                      booking_version(editing_booking)) if editing_booking else None,
        google_maps_api_key=GOOGLE_MAPS_API_KEY,
    )


@app.route('/admin/bookings/new', methods=['GET', 'POST'])
@admin_required
def admin_booking_on_behalf():
    return booking_request()


@app.route('/client/bookings/<int:booking_id>/edit', methods=['GET', 'POST'])
def client_edit_booking(booking_id):
    return booking_request()


def booking_schedule_data(booking):
    try:
        saved = json.loads(booking.event_schedule or "{}")
    except (TypeError, ValueError):
        return {}
    if isinstance(saved, dict):
        return saved
    return {'events': saved} if isinstance(saved, list) else {}


def booking_original_schedule(booking, saved=None):
    saved = booking_schedule_data(booking) if saved is None else saved
    schedule_events = saved.get('events')
    if not isinstance(schedule_events, list) or not schedule_events or not all(isinstance(event, dict) for event in schedule_events):
        schedule_events = [{
            "date": booking.event_date.isoformat(),
            "start_time": booking.start_time,
            "finish_time": booking.finish_time,
            "event_address": booking.event_address,
            "event_type": booking.event_type,
            "theme": booking.theme,
            "pitch_fee_required": booking.pitch_fee_required,
            "publicity_type": booking.publicity_type,
        }]
    return schedule_events


def booking_schedule_events(booking):
    schedule_events = booking_original_schedule(booking)
    extensions = app.extensions.get('booking_extensions')
    return extensions.apply_schedule(booking, schedule_events) if extensions else schedule_events


app.extensions['event_till_timers'] = lambda events, today: till_timer_catalog(
    events, Booking, booking_original_schedule, app.extensions.get('booking_extensions'), today)


def send_booking_status_email(booking):
    if not RESEND_API_KEY:
        print("Booking status email was not sent: RESEND_API_KEY is not configured.")
        return False

    accepted = booking.status == "Accepted"
    status_text = "accepted" if accepted else "declined"
    lines = [
        f"Booking request {booking.public_reference} has been {status_text}.",
        "",
        f"Hello {booking.first_name},",
        "",
        (
            "We are pleased to accept your booking request. CL Paints will contact you to confirm the final arrangements."
            if accepted
            else "Thank you for your booking request. Unfortunately, CL Paints is unable to accept it at this time. Please reply if you would like to discuss alternatives."
        ),
        "",
        "BOOKING DETAILS",
        f"Client: {booking.first_name} {booking.last_name}",
        f"Phone: {booking.phone}",
        f"Email: {booking.email}",
    ]

    for index, event in enumerate(booking_schedule_events(booking), start=1):
        lines.extend([
            "",
            f"Event day {index}",
            f"Date: {event.get('date', '')}",
            f"Time: {event.get('start_time', '')} to {event.get('finish_time', '')}",
            f"Address: {event.get('event_address', '')}",
            f"Event: {event.get('event_type', '')} - {event.get('theme', '')}",
            f"Event setting: {event.get('publicity_type', '')}",
        ])

    total = Decimal(booking.total_event_cost or 0) + Decimal(booking.travel_charge or 0)
    lines.extend([
        "",
        f"Payment preference: {booking.payment_preference}",
        f"Event estimate: £{Decimal(booking.total_event_cost or 0):.2f}",
        f"Travel: £{Decimal(booking.travel_charge or 0):.2f}",
        f"Current total: £{total:.2f}",
        "",
        "CL Paints",
        "info@clpaints.com",
    ])

    try:
        send_portal_email({
            "from": "CL Paints <info@clpaints.com>",
            "to": [booking.email],
            "subject": f"Booking request {booking.public_reference} {status_text}",
            "text": "\n".join(lines),
        })
        return True
    except Exception as email_error:
        print("Booking status email failed:", email_error)
        return False

@app.get("/admin/waivers")
@admin_required

def admin_waivers():
    return redirect(url_for("admin_participants"))

def admin_bookings_context():
    from business_tools import booking_search_filter
    from zoneinfo import ZoneInfo

    today = datetime.now(ZoneInfo('Europe/London')).date()
    filters = [('all','All bookings'),('review','Awaiting review'),('payment','Reviewed — awaiting payment'),('confirmed','All time bookings confirmed'),
               ('declined','Declined'),('cancelled','Cancelled'),('completed','Completed'),
               ('upcoming','Future bookings confirmed'),('requests','Change / cancellation requests'),
               ('acknowledgement','Awaiting client acknowledgement'),
               ('deposit','Deposits due'),('balance','Balances outstanding')]
    may_view_pitch = app.extensions['pos_access'].allowed('admin_cash_movements')
    if may_view_pitch:
        filters.append(('pitch_fees','Pitch fees outstanding'))
    active_filter = request.args.get('filter', 'all')
    if active_filter not in dict(filters):
        abort(400)
    query = search_query(request.args.get('q', ''))
    candidates = Booking.query
    if query:
        candidates = candidates.filter(booking_search_filter(db, Booking, query))
    bookings = candidates.order_by(Booking.submitted_at.desc(), Booking.id.desc()).all()
    pending_ids = set(db.session.scalars(db.select(BookingRequest.booking_id).where(
        BookingRequest.status == 'Pending').distinct()))
    Change = notification_models[0]
    pending_acknowledgements = set(db.session.scalars(db.select(Change.booking_id).where(
        Change.acknowledged_at.is_(None)).distinct()))
    active_statuses = ('Accepted', 'Under Review', 'Awaiting Payment')
    active = [booking for booking in bookings if booking.status in active_statuses]
    payment_summaries = app.extensions.get('booking_payment_summaries')
    payments = payment_summaries(active) if payment_summaries else {
        booking.id: app.extensions['payment_summary'](booking) for booking in active
    }
    pitch_summaries = {booking.id:app.extensions['pitch_fee_tracker'](booking) for booking in bookings} if may_view_pitch else {}
    pitch_active = {booking.id for booking in bookings if booking.status in ('Accepted','Completed','Under Review','Awaiting Payment')}
    pitch_outstanding = sum((r['remaining'] for bid,r in pitch_summaries.items() if bid in pitch_active),Decimal(0))
    pitch_overdue = sum((r['overdue'] for bid,r in pitch_summaries.items() if bid in pitch_active),0)
    filter_counts = dict.fromkeys(dict(filters), 0)
    matching = []
    booking_days = {}
    for booking in bookings:
        payment = payments.get(booking.id)
        flags = dict(all=True, review=booking.status == 'Under Review', payment=booking.status == 'Awaiting Payment', confirmed=booking.status == 'Accepted',
            upcoming=booking.status == 'Accepted' and bool(admin_upcoming_booking_days(booking_original_schedule(booking), today)),
            deposit=bool(payment and payment['deposit'] > payment['paid'] and payment['deposit_due'] and payment['deposit_due'] <= today),
            balance=bool(payment and payment['outstanding'] > 0),
            acknowledgement=booking.id in pending_acknowledgements,
            requests=booking.id in pending_ids, cancelled=booking.status == 'Cancelled', declined=booking.status == 'Declined',
            completed=booking.status == 'Completed')
        if may_view_pitch:
            flags['pitch_fees'] = booking.id in pitch_active and pitch_summaries[booking.id]['remaining'] > 0
        for key, matches in flags.items():
            filter_counts[key] += int(matches)
        if flags[active_filter]:
            booking_days[booking.id] = booking_display_day(booking, booking_original_schedule(booking), today)
            matching.append(booking)
    def date_order(booking):
        _, start = booking_days[booking.id]
        past = start.date() < today
        minutes = start.date().toordinal() * 1440 + start.hour * 60 + start.minute
        return past, -minutes if past else minutes, -booking.id

    matching.sort(key=date_order)
    page_size = 25
    pages = max(1, (len(matching) + page_size - 1) // page_size)
    page = min(max(request.args.get('page', 1, type=int), 1), pages)
    visible = matching[(page - 1) * page_size:page * page_size]
    return dict(
        visible_bookings=visible,
        booking_account_ids=app.extensions['booking_account_ids'](visible),
        booking_checklists=app.extensions['booking_checklists']([booking.id for booking in visible]),
        pending_acknowledgements=pending_acknowledgements,
        booking_filters=filters, active_booking_filter=active_filter, booking_filter_counts=filter_counts,
        booking_query=query, booking_page=page, booking_pages=pages, booking_matches=len(matching),
        booking_days=booking_days,
        pitch_summaries=pitch_summaries, pitch_outstanding=pitch_outstanding, pitch_overdue=pitch_overdue, may_view_pitch=may_view_pitch,
        booking_calendar_links={booking.id: booking_calendar_link(booking, booking_days[booking.id]) for booking in visible},
        booking_pdf_csrf=session.setdefault('client_csrf', secrets.token_urlsafe(32)),
    )


app.extensions['admin_bookings_context']=admin_bookings_context

@app.get("/admin/bookings")
@admin_required
def admin_bookings():
    # The two original URLs now open one workspace when both permissions are granted.
    # Calendar-only/bookings-only staff retain their restricted original view.
    if not session.get('pos_staff_id') or app.extensions['pos_access'].allowed('admin_calendar'):
        return app.view_functions['admin_calendar']()
    return render_template('admin_bookings.html',**admin_bookings_context())


@app.post('/admin/bookings/requests.pdf')
@admin_required
def admin_booking_requests_pdf():
    from booking_request_pdf import BOOKING_CONTACT_LABELS, booking_request_pdf, booking_request_sections

    csrf = session.get('client_csrf', '')
    if not csrf or not secrets.compare_digest(csrf.encode(), request.form.get('csrf_token', '').encode()):
        abort(400)
    list_filters = dict(filter=request.form.get('filter', 'all'), q=request.form.get('q', ''),
                        page=request.form.get('page', 1, type=int))
    individual = request.form.get('single')
    selected = [individual] if individual else request.form.getlist('booking_id')
    if not selected:
        return redirect(url_for('admin_bookings', **list_filters, pdf_empty=1))
    if len(selected) > 25 or any(not value.isascii() or not value.isdecimal() or len(value) > 10 for value in selected):
        abort(400)
    ids = list(dict.fromkeys(int(value) for value in selected))
    bookings = {booking.id: booking for booking in Booking.query.filter(Booking.id.in_(ids)).all()}
    if len(bookings) != len(ids):
        abort(404)
    business = get_business_settings()
    media = app.extensions['native_booking_media']
    design_files = {}
    for booking_id, filename in db.session.query(media.booking_id, media.filename).filter(
            media.booking_id.in_(ids)).order_by(media.id):
        design_files.setdefault(booking_id, []).append(filename)
    sections = {booking_id: booking_request_sections(booking, booking_original_schedule,
                booking_schedule_data(booking), design_files.get(booking_id, ())) for booking_id, booking in bookings.items()}
    if request.form.get('action') != 'download':
        previews = [(bookings[booking_id], sections[booking_id]) for booking_id in ids]
        response = app.make_response(render_template('admin_booking_pdf_preview.html', previews=previews,
            business=business, contact_labels=BOOKING_CONTACT_LABELS, csrf=csrf, list_filters=list_filters))
    elif len(ids) == 1:
        booking_id = ids[0]
        response = send_file(booking_request_pdf(bookings[booking_id], sections[booking_id], business),
                             mimetype='application/pdf', as_attachment=True, download_name=f'booking-request-{booking_id}.pdf')
    else:
        from io import BytesIO
        from zipfile import ZipFile

        output = BytesIO()
        with ZipFile(output, 'w') as archive:
            for booking_id in ids:
                pdf = booking_request_pdf(bookings[booking_id], sections[booking_id], business)
                archive.writestr(f'booking-request-{booking_id}.pdf', pdf.getvalue())
        output.seek(0)
        response = send_file(output, mimetype='application/zip', as_attachment=True, download_name='booking-requests.zip')
    response.cache_control.no_store = True
    return response


def admin_upcoming_booking_days(events, today):
    upcoming = []
    for index, event in enumerate(events):
        try:
            if datetime.strptime(event.get('date', ''), '%Y-%m-%d').date() >= today:
                upcoming.append((index, event))
        except (ValueError, TypeError):
            continue
    return upcoming


def booking_display_day(booking, events, today, preferred_index=None):
    dated = []
    for index, event in enumerate(events, 1):
        try:
            start = datetime.fromisoformat(f"{event['date']}T{event['start_time']}")
            end = datetime.fromisoformat(f"{event['date']}T{event['finish_time']}")
        except (KeyError, ValueError, TypeError):
            continue
        if 1900 <= start.year <= 2100 and end > start:
            dated.append((index, start))
    preferred = next((item for item in dated if item[0] == preferred_index), None)
    if preferred:
        return preferred
    if not dated:
        return None, datetime.combine(booking.event_date, datetime.min.time())
    upcoming = [item for item in dated if item[1].date() >= today]
    return (min(upcoming, key=lambda item: item[1]) if upcoming else max(dated, key=lambda item: item[1]))


def booking_calendar_link(booking, day):
    index, start = day
    if index and booking.status != 'Declined':
        return url_for('admin_calendar', month=start.strftime('%Y-%m'), _anchor=f'calendar-booking-{booking.id}-{index}')
    return None


@app.get('/admin/bookings/<int:booking_id>')
@admin_required
def admin_booking_detail(booking_id):
    from zoneinfo import ZoneInfo

    booking = db.get_or_404(Booking, booking_id)
    saved = booking_schedule_data(booking)
    events = app.extensions['booking_extensions'].apply_schedule(booking, booking_original_schedule(booking, saved))
    payment = app.extensions['payment_summary'](booking)
    upcoming = admin_upcoming_booking_days(events, datetime.now(ZoneInfo('Europe/London')).date())
    Staff, Assignment, _, _ = staff_time_models
    keys = {f'b:{booking.id}:{index}' for index, _ in upcoming}
    assigned = set(db.session.scalars(db.select(Assignment.event_key).join(
        Staff, Assignment.staff_id == Staff.id).where(Assignment.enabled.is_(True), Staff.active.is_(True),
        Assignment.event_key.in_(keys)))) if keys and booking.status == 'Accepted' else set()
    invoices = app.extensions['booking_invoices_by_id']([booking.id]) if booking.status == 'Under Review' else {}
    pricing_rules = DEFAULT_BUSINESS_SETTINGS.copy()
    if isinstance(saved.get('pricing_rules'), dict):
        pricing_rules.update(saved['pricing_rules'])
    row = {
        'booking': booking, 'events': events, 'same_details': bool(saved.get('same_details')),
        'total_hours': sum(float(event.get('duration_hours') or 0) for event in events),
        'final_total': payment['total'], 'pricing_rules': pricing_rules,
        'public_event_count': sum(event.get('publicity_type') == 'Public' for event in events),
        'payment_outstanding': payment['outstanding'], 'payment': payment,
        'readiness': {
            'venue': all((event.get('event_address') or '').strip() for _, event in upcoming),
            'staff': keys <= assigned,
        } if booking.status == 'Accepted' and upcoming else None,
        'invoice_amount_warnings': app.extensions['invoice_amount_warnings'](invoices.get(booking.id, ()), payment),
        'created_events': Event.query.filter_by(booking_id=booking.id).order_by(Event.booking_day_number).all(),
    }
    Change = notification_models[0]
    has_acknowledgement = Change.query.filter_by(booking_id=booking.id, acknowledged_at=None).first() is not None
    calendar_day = request.args.get('calendar_day', type=int)
    display_day = booking_display_day(booking, events, datetime.now(ZoneInfo('Europe/London')).date(), calendar_day)
    if app.extensions['pos_access'].allowed('admin_cash_movements'):
        row['pitch_fees'] = app.extensions['pitch_fee_tracker'](booking)
    response = app.make_response(render_template(
        'admin_booking_detail.html', row=row, booking=booking,
        booking_checklists=app.extensions['booking_checklists']([booking.id]),
        booking_payment_proofs=app.extensions['payment_proof_ids'],
        pending_acknowledgements={booking.id} if has_acknowledgement else set(),
        booking_calendar_url=booking_calendar_link(booking, display_day),
        returning_to_calendar=calendar_day is not None and calendar_day == display_day[0],
    ))
    response.headers['Cache-Control'] = 'private, no-store'
    return response


@app.post("/admin/bookings/<int:booking_id>/manage")
@admin_required
def admin_manage_booking(booking_id):
    app.extensions['lock_booking_slots'](booking_id)
    booking = Booking.query.filter_by(id=booking_id).with_for_update().first()
    if booking is None:
        return redirect(url_for("admin_bookings"))

    from client_notifications import booking_snapshot
    previous_snapshot = booking_snapshot(booking, booking_schedule_events)
    previous_status = booking.status
    action = request.form.get("action", "update")
    from_payments = action == 'accept' and request.form.get('from_payments') == 'yes'
    with_event_pack = action == 'accept' and request.form.get('select_event_pack') == 'yes'
    if from_payments or with_event_pack:
        token = session.get('client_csrf', '')
        if not token or not secrets.compare_digest(token, request.form.get('csrf_token', '')):
            abort(400)
        if previous_status not in ('Under Review', 'Awaiting Payment'):
            return redirect(url_for('admin_payments', booking_id=booking.id))
    if (action in ('accept', 'request_payment') or
            (action == 'update' and request.form.get('status') in ('Accepted', 'Awaiting Payment'))):
        pending_edit = pending_booking_confirmation_edit(booking)
        if pending_edit:
            return redirect(url_for('admin_booking_request', request_id=pending_edit.id))
    from booking_on_behalf import pending_agreement
    if pending_agreement(booking) and (action in ('accept', 'request_payment') or (action == 'update' and request.form.get('status') in ('Accepted', 'Awaiting Payment'))):
        return redirect(url_for('admin_booking_detail', booking_id=booking.id, consent_pending=booking.id))
    if action == "accept":
        booking.status = "Accepted"
    elif action == "decline":
        booking.status = "Declined"
    elif action == 'request_payment':
        if booking.status not in ('Under Review', 'Awaiting Payment', 'Accepted'):
            return redirect(url_for('admin_booking_detail', booking_id=booking.id, payment_error='review'))
        booking.status = 'Awaiting Payment'
    elif action == "update":
        requested_status = request.form.get("status", booking.status)
        if requested_status in {"Under Review", "Awaiting Payment", "Accepted", "Declined"}:
            booking.status = requested_status
    else:
        return redirect(url_for("admin_bookings"))

    schedule_data = booking_schedule_data(booking)
    schedule_events = booking_original_schedule(booking, schedule_data)

    if booking.status in ('Awaiting Payment', 'Accepted') and booking.status != previous_status:
        if booking_confirmation_time_blocked(booking):
            db.session.rollback()
            return redirect(url_for('admin_booking_detail', booking_id=booking.id, update_error='blocked'))

    pricing_rules = DEFAULT_BUSINESS_SETTINGS.copy()
    if isinstance(schedule_data.get('pricing_rules'), dict):
        pricing_rules.update(schedule_data['pricing_rules'])
    remaining_travel_cap = Decimal(pricing_rules["travel_cap"])
    total_travel_charge = Decimal("0.00")
    for index, event in enumerate(schedule_events):
        try:
            travel_miles = Decimal(request.form.get(
                f"travel_miles_{index}", str(event.get("travel_miles", "0"))
            ) or "0")
        except InvalidOperation:
            return redirect(url_for('admin_booking_detail', booking_id=booking.id, update_error='travel'))
        if travel_miles < 0 or travel_miles > Decimal("10000"):
            return redirect(url_for('admin_booking_detail', booking_id=booking.id, update_error='travel'))
        charge_before_cap = max(Decimal("0.00"), travel_miles - Decimal(pricing_rules["free_miles"])) * Decimal(pricing_rules["mile_rate"])
        day_travel_charge = min(charge_before_cap, remaining_travel_cap)
        event["travel_miles"] = str(travel_miles.normalize())
        event["travel_charge"] = str(day_travel_charge.quantize(Decimal("0.01")))
        total_travel_charge += day_travel_charge
        remaining_travel_cap -= day_travel_charge

    schedule_data["events"] = schedule_events
    booking.event_schedule = json.dumps(schedule_data)
    booking.travel_charge = total_travel_charge.quantize(Decimal("0.01"))
    if not from_payments:
        booking.internal_notes = request.form.get("internal_notes", "").strip() or None

    if request.form.get("sign_on_behalf") == "yes":
        company_signature = request.form.get("company_signature", "").strip()
        if not company_signature:
            return redirect(url_for('admin_booking_detail', booking_id=booking.id, update_error='signature'))
        booking.company_signature = company_signature

    from payment_workflow import confirmation_ready
    if booking.status == 'Accepted' and previous_status != 'Accepted':
        if previous_status == 'Under Review':
            can_confirm = (app.extensions['payment_summary'](booking)['total'] == 0 or
                           (action == 'accept' and confirmation_ready(booking)))
        else:
            can_confirm = previous_status == 'Awaiting Payment' and confirmation_ready(booking)
        if not can_confirm:
            db.session.rollback()
            return redirect(url_for('admin_booking_detail', booking_id=booking.id, payment_error='confirmation', payment_booking=booking.id))
        app.extensions['replace_giveaway_hold'](booking)
        if with_event_pack:
            try:
                app.extensions['publish_confirmation_pack'](booking.id, set(request.form.getlist('event_pack_item')))
            except ValueError as error:
                db.session.rollback()
                flash(str(error), 'error')
                return redirect(url_for('admin_booking_pack', booking_id=booking.id))
    if booking.status == 'Declined' and previous_status != 'Declined':
        app.extensions['release_booking_reward'](booking)
        app.extensions['release_giveaway_voucher'](booking)
    status_email_sent = app.extensions['client_booking_updated'](
        booking, previous_snapshot, booking_schedule_events, request_acknowledgement=action == 'update')
    db.session.commit()
    staff_can_assign = not session.get('pos_staff_id') or app.extensions['pos_access'].allowed('admin_staff_timesheets')
    if staff_can_assign and (action == 'accept' or (action == 'update' and status_email_sent is None)) and booking.status in ('Under Review', 'Accepted'):
        return redirect(url_for('admin_staff_timesheets', assign_booking=booking.id))
    return redirect(url_for(
        'admin_booking_detail',
        booking_id=booking.id,
        updated=booking.id,
        status_email="sent" if status_email_sent else ("failed" if status_email_sent is False else None),
    ))


def pending_booking_confirmation_edit(booking):
    return BookingRequest.query.filter_by(pending_key=f'{booking.id}:edit', status='Pending').first()


def booking_confirmation_time_blocked(booking):
    client_id = app.extensions['booking_calendar_client_id'](booking)
    for event in booking_schedule_events(booking):
        start = datetime.fromisoformat(event['date'] + 'T' + event['start_time'])
        end = datetime.fromisoformat(event['date'] + 'T' + event['finish_time'])
        if (app.extensions['blocked_booking_time'](start, end, client_id) or
                app.extensions['booking_slot_reserved'](start,end,booking.id)):
            return True
    return False


def booking_confirmation_blocker(booking, payment):
    from booking_on_behalf import pending_agreement
    from payment_workflow import confirmation_payment_remaining

    if pending_booking_confirmation_edit(booking):
        return 'Review the pending booking change before confirming.'
    if pending_agreement(booking):
        return 'Client agreement awaiting signature.'
    remaining = confirmation_payment_remaining(payment)
    if remaining and payment['total'] > 0:
        label = 'deposit' if payment['deposit'] > 0 else 'full payment'
        return f'£{remaining:.2f} of the {label} still needed to confirm.'
    if booking_confirmation_time_blocked(booking):
        return 'The booking overlaps unavailable time. Review the event schedule before confirming.'
    return None


app.extensions['booking_confirmation_blocker'] = booking_confirmation_blocker
app.extensions['booking_confirmation_time_blocked'] = booking_confirmation_time_blocked


@app.post("/admin/bookings/<int:booking_id>/create-events")
@admin_required
def admin_create_booking_events(booking_id):
    booking = db.session.get(Booking, booking_id)
    if booking is None:
        return redirect(url_for("admin_bookings"))
    if booking.status != "Accepted":
        return redirect(url_for("admin_bookings", event_error="not_accepted"))

    public_days = [
        (day_number, event_data)
        for day_number, event_data in enumerate(booking_schedule_events(booking), start=1)
        if event_data.get("publicity_type") == "Public"
    ]
    if not public_days:
        return redirect(url_for("admin_bookings", event_error="not_public"))

    created_count = 0
    for day_number, event_data in public_days:
        existing = Event.query.filter_by(
            booking_id=booking.id,
            booking_day_number=day_number,
        ).first()
        if existing is not None:
            continue
        try:
            event_date = datetime.strptime(event_data.get("date", ""), "%Y-%m-%d").date()
        except ValueError:
            return redirect(url_for("admin_bookings", event_error="date"))

        event_name = (
            f"{event_data.get('event_type', 'Public event')} - "
            f"{booking.first_name} {booking.last_name} "
            f"(Booking #{booking.id}, Day {day_number})"
        )[:200]
        public_event = Event(
            name=event_name,
            event_date=event_date,
            event_address=event_data.get("event_address", ""),
            status="Closed",
            is_current=False,
            booking_id=booking.id,
            booking_day_number=day_number,
        )
        db.session.add(public_event)
        db.session.flush()
        db.session.add(loyalty_models[0](event_id=public_event.id, token=secrets.token_urlsafe(32)))
        created_count += 1

    db.session.commit()
    return redirect(url_for(
        "admin_events" if request.form.get('return_to') == 'events' else "admin_bookings",
        events_created=created_count,
        booking=booking.id,
    ))


@app.post("/admin/referral-codes")
@admin_required
def admin_create_referral_code():
    code = request.form.get("code", "").strip().upper()
    expires_raw = request.form.get("expires_at", "").strip()
    if not code:
        return redirect(url_for("admin_rewards", referral_error="code"))

    try:
        expires_at = datetime.strptime(expires_raw, "%Y-%m-%d").date() if expires_raw else None
    except ValueError:
        return redirect(url_for("admin_rewards", referral_error="date"))

    referral = ReferralCode.query.filter_by(code=code).first()
    if referral is None:
        referral = ReferralCode(code=code, expires_at=expires_at, active=True)
        db.session.add(referral)
    else:
        referral.expires_at = expires_at
        referral.active = True
    db.session.commit()
    return redirect(url_for("admin_rewards", referral_added=code))


@app.post("/admin/referral-codes/import")
@admin_required
def admin_import_referral_codes():
    upload = request.files.get("referral_csv")
    if upload is None or not upload.filename:
        return redirect(url_for("admin_rewards", referral_error="file"))

    try:
        contents = upload.stream.read(2_000_001)
        if len(contents) > 2_000_000:
            return redirect(url_for("admin_rewards", referral_error="size"))
        reader = csv.DictReader(StringIO(contents.decode("utf-8-sig")))
    except (UnicodeDecodeError, csv.Error):
        return redirect(url_for("admin_rewards", referral_error="file"))

    headers = {
        header.strip().lower().replace(" ", "").replace("_", ""): header
        for header in (reader.fieldnames or [])
    }
    code_header = next(
        (headers[key] for key in ("code", "referralcode") if key in headers),
        None,
    )
    expiry_header = next(
        (headers[key] for key in ("expires", "expiresat", "expiry", "expirydate") if key in headers),
        None,
    )
    active_header = headers.get("active") or headers.get("status")
    if code_header is None:
        return redirect(url_for("admin_rewards", referral_error="header"))

    imported_count = 0
    skipped_count = 0
    for row_number, row in enumerate(reader, start=1):
        if row_number > 5000:
            skipped_count += 1
            continue
        code = (row.get(code_header) or "").strip().upper()
        if not code:
            skipped_count += 1
            continue

        expires_at = None
        expiry_text = (row.get(expiry_header) or "").strip() if expiry_header else ""
        if expiry_text:
            for date_format in ("%Y-%m-%d", "%d/%m/%Y"):
                try:
                    expires_at = datetime.strptime(expiry_text, date_format).date()
                    break
                except ValueError:
                    continue
            if expires_at is None:
                skipped_count += 1
                continue

        active_text = (row.get(active_header) or "active").strip().lower() if active_header else "active"
        active = active_text not in {"no", "false", "0", "inactive", "expired", "disabled"}
        if expires_at and expires_at < datetime.now().date():
            active = False

        referral = ReferralCode.query.filter_by(code=code).first()
        if referral is None:
            referral = ReferralCode(code=code)
            db.session.add(referral)
        referral.expires_at = expires_at
        referral.active = active
        imported_count += 1

    db.session.commit()
    return redirect(url_for(
        "admin_rewards",
        referral_imported=imported_count,
        referral_skipped=skipped_count,
    ))


@app.post("/admin/referral-codes/<int:code_id>/deactivate")
@admin_required
def admin_deactivate_referral_code(code_id):
    referral = db.session.get(ReferralCode, code_id)
    if referral is not None:
        referral.active = False
        db.session.commit()
    return redirect(url_for("admin_rewards"))

@app.get("/admin/participants")
@admin_required
def admin_participants():
    from sqlalchemy.orm import joinedload
    from waiver_search import search_date

    query = search_query(request.args.get('q', ''))
    today = uk_today()
    expiry_start, expiry_end = expiry_window(today)
    active = (Waiver.is_archived.is_(False), Waiver.status != 'Superseded')
    pagination = None
    waiver_matches = []
    event_groups = []
    selected_folder = None
    folder_participants = []

    if query:
        pagination, waiver_matches = find_waivers(
            db, Waiver, Participant, ClientAccount, loyalty_models[3], LegacyWaiver,
            query, today,
        )
    elif 'folder' in request.args:
        folder = request.args.get('folder', '')
        if folder == 'event':
            event_id = request.args.get('event_id', type=int)
            event = db.get_or_404(Event, event_id) if event_id and 0 < event_id <= 2_147_483_647 else None
            if event is None:
                abort(404)
            selected_folder = dict(label=event.name, occurs=event.event_date, args=dict(folder=folder, event_id=event.id))
            scope = (Waiver.event_id == event.id,)
        elif folder == 'history':
            name = request.args.get('event_name', '')[:200]
            date_text = request.args.get('event_date', '')
            event_date = search_date(date_text) if date_text else None
            if date_text and not event_date:
                abort(400)
            selected_folder = dict(label=name or 'Unknown Event', occurs=event_date,
                                   args=dict(folder=folder, event_name=name, event_date=date_text))
            scope = (Waiver.event_id.is_(None), Waiver.event_date == event_date,
                     db.func.coalesce(Waiver.event_name, '') == name)
        else:
            abort(404)
        pagination = Participant.query.join(Waiver).options(joinedload(Participant.waiver)).filter(
            *active, *scope).order_by(Waiver.signed_date.desc(), Participant.last_name, Participant.id
                                     ).paginate(per_page=25, error_out=False)
        folder_participants = pagination.items
    else:
        history_name = db.case((Waiver.event_id.is_(None), db.func.coalesce(Waiver.event_name, '')))
        history_date = db.case((Waiver.event_id.is_(None), Waiver.event_date))
        latest = db.func.max(Waiver.signed_date)
        pagination = db.session.query(Waiver.event_id, history_name, history_date, db.func.count(Participant.id)).join(
            Waiver, Waiver.id == Participant.waiver_id).filter(*active).group_by(
            Waiver.event_id, history_name, history_date).order_by(
            latest.desc(), Waiver.event_id, history_name, history_date).paginate(per_page=20, error_out=False)
        entries = {event.id: event for event in Event.query.filter(
            Event.id.in_([entry.event_id for entry in pagination.items if entry.event_id is not None]))}
        for event_id, name, event_date, people in pagination.items:
            if event := entries.get(event_id):
                event_groups.append(dict(label=event.name, occurs=event.event_date, people=people,
                                         args=dict(folder='event', event_id=event.id)))
            else:
                event_groups.append(dict(label=name or 'Unknown Event', occurs=event_date, people=people,
                                         args=dict(folder='history', event_name=name or '',
                                                   event_date=event_date.isoformat() if event_date else '')))

    if request.args.get('fragment') == 'records':
        response = app.make_response(render_template('_participant_waiver_browser.html', event_groups=event_groups,
            selected_folder=selected_folder, folder_participants=folder_participants, q=query,
            pagination=pagination, waiver_matches=waiver_matches))
        response.headers['Cache-Control'] = 'private, no-store'
        return response

    count = db.func.count(Waiver.id)
    valid_count, expiring_soon_count, expired_count = db.session.query(
        count.filter(Waiver.expiry_date >= expiry_end),
        count.filter(Waiver.expiry_date >= expiry_start, Waiver.expiry_date < expiry_end),
        count.filter(Waiver.expiry_date < expiry_start),
    ).filter(*active).one()
    participant_count = Participant.query.join(Waiver).filter(*active).count()
    response = app.make_response(render_template(
        'admin_participants.html',
        event_groups=event_groups,
        selected_folder=selected_folder,
        folder_participants=folder_participants,
        participant_count=participant_count,
        valid_count=valid_count,
        expiring_soon_count=expiring_soon_count,
        expired_count=expired_count,
        q=query,
        pagination=pagination,
        waiver_matches=waiver_matches,
        waiver_csrf=session.setdefault('client_csrf', secrets.token_urlsafe(32)),
    ))
    response.headers['Cache-Control'] = 'private, no-store'
    return response

@app.get("/admin/waivers/archived")
@admin_required
def admin_archived_waivers():
    archived_waivers = (
        Waiver.query
        .filter(Waiver.is_archived.is_(True))
        .order_by(Waiver.archived_at.desc())
        .all()
    )

    return render_template(
        "admin_archived_waivers.html",
        waivers=archived_waivers
    )

def waiver_action_authorized():
    token = session.get('client_csrf', '')
    return bool(token and hmac.compare_digest(token.encode(), request.headers.get('X-CSRF-Token', '').encode()))


@app.post("/admin/waivers/<int:waiver_id>/archive")
@admin_required
def archive_waiver(waiver_id):
    from staff_permissions import recorded_actor

    if not waiver_action_authorized():
        return jsonify(error='Refresh the page before changing this waiver.'), 400
    waiver = db.session.get(Waiver, waiver_id)

    if waiver is None:
        return jsonify({"error": "Waiver not found."}), 404

    if waiver.is_archived:
        return jsonify({"error": "Waiver is already archived."}), 400

    waiver.is_archived = True
    waiver.archived_at = datetime.now(UK_ZONE).replace(tzinfo=None)
    waiver.archived_by = recorded_actor('Portal administrator')[:100]

    try:
        db.session.commit()
    except SQLAlchemyError:
        db.session.rollback()
        return jsonify({"error": "Unable to archive waiver."}), 500

    return jsonify({
        "success": True,
        "message": "Waiver archived successfully."
    })

@app.post("/admin/waivers/<int:waiver_id>/delete")
@admin_required
def delete_waiver(waiver_id):
    if not waiver_action_authorized():
        return jsonify(error='Refresh the page before changing this waiver.'), 400
    waiver = db.session.get(Waiver, waiver_id)

    if waiver is None:
        return jsonify({"error": "Waiver not found."}), 404

    if PosSale.query.filter_by(waiver_id=waiver.id).first():
        return jsonify({"error": "This waiver is linked to a till sale. Archive it instead to preserve sale records."}), 409

    _, balance_model, visit_model, custodian_model, transfer_model = loyalty_models
    member_ids = [person.id for person in waiver.participants]
    if WaiverRenewal.query.filter(db.or_(WaiverRenewal.source_participant_id.in_(member_ids),
            WaiverRenewal.renewed_waiver_id == waiver.id)).first():
        return jsonify(error='This waiver is linked to a renewal. Archive it instead to preserve the consent history.'),409
    protected = (balance_model.query.filter(balance_model.participant_id.in_(member_ids)).first()
        or visit_model.query.filter(visit_model.participant_id.in_(member_ids)).first()
        or custodian_model.query.filter(db.or_(custodian_model.participant_id.in_(member_ids), custodian_model.waiver_id == waiver.id)).first()
        or transfer_model.query.filter(db.or_(transfer_model.participant_id.in_(member_ids), transfer_model.target_waiver_id == waiver.id)).first())
    if protected:
        return jsonify({"error": "This waiver has loyalty or transfer history. Archive it instead to preserve member records."}), 409

    try:
        photos = ParticipantPhoto.query.filter(ParticipantPhoto.participant_id.in_(member_ids))
        for photo in lock_photo_query(db, ParticipantPhoto, photos).order_by(ParticipantPhoto.id).all():
            app.extensions['participant_photo_withdraw'](photo)
        photos.delete(synchronize_session=False)
        for person in waiver.participants:
            db.session.delete(person)

        db.session.delete(waiver)
        db.session.commit()

    except SQLAlchemyError:
        db.session.rollback()
        return jsonify(
            {"error": "Unable to delete waiver."}
        ), 500

    return jsonify({
        "success": True,
        "message": "Waiver permanently deleted."
    })


def event_cashup_destination(event):
    if event.booking_id:
        return 'admin_booking_cashup', {
            'booking_id': event.booking_id,
            'day': (event.booking_day_number or 1) - 1,
        }
    return 'admin_cash_movements', {'closed_event': event.id}


def event_moodboard_history(selected_id):
    date_order = (Event.event_date.is_(None), Event.event_date.desc(), Event.id.desc())
    history = db.session.query(Event, db.func.count(MoodboardImage.id)).select_from(Event).join(
        EventMoodboardImage, EventMoodboardImage.event_id == Event.id
    ).outerjoin(MoodboardImage, db.and_(
        MoodboardImage.id == EventMoodboardImage.image_id, MoodboardImage.active.is_(True)
    )).group_by(Event.id).order_by(*date_order).all()
    selected = next((event for event, _ in history if event.id == selected_id), None)
    return dict(
        moodboard_history=history,
        moodboard_history_event=selected,
        moodboard_history_images=saved_event_moodboard_images(selected.id) if selected else [],
        moodboard_copy_targets=Event.query.filter(Event.status != 'Archived', Event.id != selected.id)
            .order_by(*date_order).all() if selected else [],
    )


@app.get('/admin/moodboard/events')
@admin_required
def event_moodboard_editor():
    archived = request.args.get('view') == 'archived'
    event_id = request.args.get('event_id', type=int)
    events = Event.query.filter(Event.status == 'Archived' if archived else Event.status != 'Archived').order_by(Event.id.desc()).all()
    event = next((item for item in events if item.id == event_id), None)
    return render_template('admin_event_moodboard_editor.html', events=events, event=event, archived=archived,
                           client_csrf=session.setdefault('client_csrf', secrets.token_urlsafe(32)),
                           **event_moodboard_history(request.args.get('moodboard_history_id', type=int)))


@app.get("/admin/events")
@admin_required
def admin_events():
    session.setdefault("event_time_csrf", secrets.token_urlsafe(32))
    archived_view = request.args.get('view') == 'archived'
    events = Event.query.filter(Event.status == 'Archived' if archived_view else Event.status != 'Archived').order_by(Event.id.desc()).all()
    loyalty_event_id = request.args.get('loyalty_event_id', type=int)
    loyalty_event = next((event for event in events if event.id == loyalty_event_id), None)
    loyalty_code = db.session.get(loyalty_models[0], loyalty_event.id) if loyalty_event else None
    moodboard_event_id = request.args.get('moodboard_event_id', type=int)
    moodboard_event = next((event for event in events if event.id == moodboard_event_id), None)
    moodboard_history_context = {}
    if app.extensions['pos_access'].allowed('admin_event_moodboard_copy'):
        moodboard_history_context = event_moodboard_history(request.args.get('moodboard_history_id', type=int))
    waiver_event_id = request.args.get('waiver_event_id', type=int)
    waiver_qr_event = next((event for event in events if event.id == waiver_event_id), None)

    current_event = Event.query.filter_by(
        is_current=True
    ).first()

    booking_choices = []
    from zoneinfo import ZoneInfo
    today = datetime.now(ZoneInfo('Europe/London')).date()
    for booking in Booking.query.filter_by(status='Accepted').order_by(Booking.id.desc()).all():
        for day in booking_schedule_events(booking):
            if day.get('publicity_type') != 'Public':
                continue
            try:
                event_date = datetime.strptime(day.get('date', ''), '%Y-%m-%d').date()
            except (ValueError, TypeError):
                continue
            if event_date >= today:
                booking_choices.append(booking)
                break
    event_finances = {}
    event_cashup_urls = {}
    for event in events:
        booking = db.session.get(Booking, event.booking_id) if event.booking_id else None
        days = booking_schedule_events(booking) if booking else []
        index = (event.booking_day_number or 1) - 1
        day = days[index] if 0 <= index < len(days) else {}
        due = Decimal(str(day['pitch_fee_amount'])) if day.get('pitch_fee_amount') is not None else None
        payments = CashMovement.query.filter_by(event_id=event.id, kind='pitch_fee').filter(~db.exists().where(PitchFeeAllocation.movement_id == CashMovement.id)).order_by(CashMovement.id).all()
        entries = [dict(movement=m, amount=m.amount) for m in payments]
        if booking:
            tracked = next((r for r in app.extensions['pitch_fee_tracker'](booking)['rows'] if r['number'] == index+1 and r['date'] == event.event_date), None)
            if tracked:
                due, entries = tracked['due'], tracked['entries']
        paid = sum((entry['amount'] for entry in entries), Decimal('0'))
        event_finances[event.id] = dict(booking=booking, day=day, due=due, paid=paid,
            remaining=max(Decimal('0'), due-paid) if due is not None else None,
            payment=app.extensions['payment_summary'](booking) if booking else None, entries=entries)
        if not archived_view and app.extensions['kiosk_public_event'](event):
            endpoint, args = event_cashup_destination(event)
            if app.extensions['pos_access'].allowed(endpoint):
                event_cashup_urls[event.id] = url_for(endpoint, **args)

    return render_template(
        "admin_events.html",
        events=events,
        current_event=current_event, archived_view=archived_view,
        loyalty_event=loyalty_event, loyalty_code=loyalty_code,
        moodboard_event=moodboard_event, waiver_qr_event=waiver_qr_event,
        social_waiver_url=social_waiver_link() if app.extensions['pos_access'].allowed('admin_social_waiver_qr') else None,
        booking_choices=booking_choices, event_finances=event_finances, event_cashup_urls=event_cashup_urls,
        display_event_ids={event.id for event in events if not archived_view and app.extensions['kiosk_public_event'](event)},
        client_csrf=session.setdefault('client_csrf', secrets.token_urlsafe(32)),
        **moodboard_history_context,
    )


@app.post('/admin/events/from-booking')
@admin_required
def admin_event_from_booking():
    if not session.get('client_csrf') or not secrets.compare_digest(session['client_csrf'], request.form.get('csrf_token', '')):
        abort(400)
    booking_id = request.form.get('booking_id', type=int)
    if not booking_id:
        abort(400)
    return admin_create_booking_events(booking_id)


def read_standalone_event_times(event_date):
    raw_start, raw_finish = (request.form.get(key, '').strip() for key in ('start_time', 'finish_time'))
    start, finish = parse_start(raw_start), parse_start(raw_finish)
    starts, ends = event_start(event_date, start), event_start(event_date, finish)
    if raw_start and not starts:
        abort(400, 'Enter a valid UK start time for the event date.')
    if raw_finish and (not starts or not ends or ends <= starts):
        abort(400, 'Enter a valid UK finish time later than the start on the same date.')
    return start, finish


@app.post("/admin/events/create")
@admin_required
def admin_create_event():
    name = request.form.get("name", "").strip()

    event_date_raw = request.form.get("event_date", "").strip()
    event_date = (
    datetime.strptime(event_date_raw, "%Y-%m-%d").date()
    if event_date_raw
    else None
)

    start, finish = read_standalone_event_times(event_date)
    if name:
        event = Event(
            name=name,
            event_date=event_date,
            start_time=start,
            finish_time=finish,
            status="Closed",
            is_current=False
        )
        db.session.add(event)
        db.session.flush()
        db.session.add(loyalty_models[0](event_id=event.id, token=secrets.token_urlsafe(32)))
        db.session.commit()
        return redirect(url_for("admin_events", _anchor=f"event-{event.id}"))

    return redirect(url_for("admin_events"))


@app.post("/admin/events/<int:event_id>/start-time")
@admin_required
def admin_event_start_time(event_id):
    event = db.get_or_404(Event, event_id)
    token = session.get('event_time_csrf')
    if not token or not secrets.compare_digest(token, request.form.get('csrf_token', '')):
        abort(400)
    if event.booking_id or event.status == 'Archived':
        abort(400, 'This event uses its booking time or is archived.')
    event.start_time, event.finish_time = read_standalone_event_times(event.event_date)
    db.session.commit()
    return redirect(url_for('admin_events', _anchor=f'event-{event.id}'))


@app.post("/admin/events/<int:event_id>/rename")
@admin_required
def admin_rename_event(event_id):
    event = db.session.get(Event, event_id)

    if event is None:
        return redirect(url_for("admin_events"))

    new_name = request.form.get("name", "").strip()

    if new_name:
        event.name = new_name
        db.session.commit()

    return redirect(url_for("admin_events"))


@app.post("/admin/events/<int:event_id>/status")
@admin_required
def admin_set_event_status(event_id):
    event = db.session.get(Event, event_id)

    if event is None:
        return redirect(url_for("admin_events"))

    new_status = request.form.get("status", "")

    if event.status != 'Archived' and new_status in ["Open", "Closing Soon", "Closed"]:
        closing_public = (new_status == 'Closed' and event.status in ('Open', 'Closing Soon')
            and app.extensions['kiosk_public_event'](event))
        event.status = new_status
        if new_status == 'Closed':
            display = db.session.get(EventDisplaySettings, event.id)
            if not display and app.extensions['kiosk_public_event'](event):
                display = EventDisplaySettings(event_id=event.id, waiver_mode='closed')
                db.session.add(display)
            if display:
                display.mode = 'normal'
                if display.waiver_mode in ('automatic','starting','open','closing'):
                    display.waiver_mode = 'closed'
        elif new_status in ('Open','Closing Soon') and app.extensions['kiosk_public_event'](event):
            display=db.session.get(EventDisplaySettings,event.id)
            if display and display.waiver_mode=='closed':
                display.waiver_mode='automatic' if new_status=='Open' else 'closing'
        db.session.commit()
        if closing_public:
            if request.form.get('cash_up') == 'later':
                return redirect(url_for('admin_events', _anchor=f'event-{event.id}'))
            flash('Event closed.', 'success')
            endpoint, args = event_cashup_destination(event)
            return redirect(url_for(endpoint, **args))

    return redirect(url_for("admin_events"))

@app.post('/admin/events/<int:event_id>/archive')
@admin_required
def admin_archive_event(event_id):
    if not session.get('client_csrf') or not secrets.compare_digest(session['client_csrf'], request.form.get('csrf_token', '')):
        abort(400)
    event = db.get_or_404(Event, event_id)
    if KioskSession.query.filter(KioskSession.event_id == event.id, KioskSession.phase != 'closed').first():
        return redirect(url_for('admin_events', deletion_error='kiosk'))
    event.status = 'Archived'; event.is_current = False
    display = db.session.get(EventDisplaySettings, event.id)
    if display: display.mode = 'normal'
    db.session.commit()
    return redirect(url_for('admin_events', archived='yes'))

@app.post('/admin/events/<int:event_id>/restore')
@admin_required
def admin_restore_event(event_id):
    if not session.get('client_csrf') or not secrets.compare_digest(session['client_csrf'], request.form.get('csrf_token', '')):
        abort(400)
    event = db.get_or_404(Event, event_id)
    if event.status == 'Archived':
        event.status = 'Closed'; db.session.commit()
    return redirect(url_for('admin_events', restored='yes'))

@app.post("/admin/events/<int:event_id>/delete")
@admin_required
def admin_delete_event(event_id):
    event = db.session.get(Event, event_id)

    if event is None:
        return redirect(url_for("admin_events"))

    if (MoodboardOrder.query.filter_by(event_id=event.id).first()
            or EventFloatOutcome.query.filter_by(event_key=f'e:{event.id}').first()):
        return redirect(url_for('admin_events', deletion_error='linked'))

    EventCode, _, Visit, _, _ = loyalty_models
    if Visit.query.filter_by(event_id=event.id).first():
        return redirect(url_for('admin_events', deletion_error='visits'))
    if KioskSession.query.filter(KioskSession.event_id == event.id, KioskSession.phase != 'closed').first():
        return redirect(url_for('admin_events', deletion_error='kiosk'))
    try:
        # Remove event-only links, preserving waivers, artwork and loyalty history.
        EventDisplaySettings.query.filter_by(event_id=event.id).delete(synchronize_session=False)
        EventMoodboardImage.query.filter_by(event_id=event.id).delete(synchronize_session=False)
        EventCode.query.filter_by(event_id=event.id).delete(synchronize_session=False)
        KioskSession.query.filter_by(event_id=event.id, phase='closed').delete(synchronize_session=False)
        Waiver.query.filter_by(event_id=event.id).update({'event_id': None}, synchronize_session=False)
        db.session.delete(event)
        db.session.commit()
    except SQLAlchemyError:
        db.session.rollback()
        app.logger.exception('Event %s could not be deleted.', event_id)
        return redirect(url_for('admin_events', deletion_error='linked'))
    return redirect(url_for('admin_events', deleted='yes'))

@app.get("/admin/waivers/<int:waiver_id>")
@admin_required
def admin_waiver_detail(waiver_id):
    waiver = db.get_or_404(Waiver, waiver_id)
    response = app.make_response(render_template(
        "admin_waiver_detail.html",
        waiver=waiver,
        waiver_status=waiver.current_status,
        waiver_csrf=session.setdefault('client_csrf', secrets.token_urlsafe(32)),
    ))
    response.headers['Cache-Control'] = 'private, no-store'
    return response


@app.post('/admin/waivers/<int:waiver_id>/participant/<int:participant_id>/clear-allergy')
@admin_required
def admin_clear_participant_allergy(waiver_id, participant_id):
    # Restrict withdrawal handling to the owner/admin, who verifies the requester's identity.
    if session.get('pos_staff_id') or not session.get('admin_authenticated'):
        abort(403)
    token = session.get('client_csrf')
    if not token or not secrets.compare_digest(token, request.form.get('csrf_token', '')):
        abort(400)
    if request.form.get('confirmed') != 'yes':
        abort(400)
    person = Participant.query.filter_by(id=participant_id, waiver_id=waiver_id).first_or_404()
    person.allergy_status = None
    person.allergy_details = None
    person.allergy_consent_version = None
    db.session.commit()
    flash('Recorded allergy answer removed. Staff will now need to check with the participant.', 'success')
    return redirect(url_for('admin_waiver_detail', waiver_id=waiver_id))


import rewards as rewards_module
with app.app_context():
    rewards_module.engine = db.engine
app.register_blueprint(rewards_module.app)
from rewards_transfer import register_transfer
register_transfer(app, rewards_module.engine, admin_required)

from reports import register_reports
register_reports(app, db, Booking, Waiver, Participant, ReportLocation, booking_schedule_events, admin_required, BusinessSetting)


from business_settings import register_settings
get_business_settings = register_settings(app, db, BusinessSetting, AdminCredential, AdminPasswordReset, admin_required, ADMIN_PASSWORD, ADMIN_EMAIL)
from email_delivery_queue import register as register_email_delivery_queue
register_email_delivery_queue(app, db, EmailDeliveryJob, BusinessSetting, get_business_settings, admin_required)
from moodboard_payments import register as register_moodboard_payments
from moodboard_export import event_design_groups, register as register_moodboard_export
register_moodboard_export(app, db, Event, EventMoodboardImage, get_moodboard_prices, admin_required)
register_moodboard_payments(app, db, MoodboardOrder, Event, EventMoodboardImage,
                           get_moodboard_prices, get_business_settings, admin_required, BusinessSetting)


def send_portal_email(payload, *, security=False):
    from outgoing_emails import deliver
    delivery_key = provider_token.get()

    def provider_send(message):
        if not RESEND_API_KEY:
            raise RuntimeError('Email service is not configured.')
        if delivery_key:
            return resend.Emails.send(message, {'idempotency_key': f'cl-paints/{delivery_key}'})
        return resend.Emails.send(message)
    return deliver(app, db, OutgoingEmail, payload, provider_send, security=security, delivery_key=delivery_key)


def send_admin_booking_email(booking, update, endpoint='admin_bookings', **params):
    settings = get_business_settings()
    if settings['admin_booking_email_enabled'] != 'yes':
        return None
    link = settings['public_app_url'].rstrip('/') + url_for(endpoint, **params)
    return send_client_email(settings['contact_email'], f'CL Paints: {update}',
        f'{update} for booking {booking.public_reference}.\n\nOpen the admin portal: {link}')


app.extensions['admin_booking_email'] = send_admin_booking_email


def send_client_email(to, subject, body, html_body=None, attachments=None, *, security=False):
    try:
        payload = {'from': 'CL Paints <info@clpaints.com>', 'to': [to], 'subject': subject, 'text': body}
        if html_body:
            payload['html'] = html_body
        if attachments:
            payload['attachments'] = attachments
        send_portal_email(payload, security=security)
        return True
    except Exception:
        app.logger.warning('Client email delivery failed.')
        return False


def send_security_email(*args):
    return send_client_email(*args, security=True)


from marketing import register as register_marketing
register_marketing(app, db, marketing_models, Waiver, admin_required, lambda *args: send_client_email(*args))
from connecteam_rota import register as register_connecteam
register_connecteam(app, db, ConnecteamShiftLink, BusinessSetting, Booking, booking_schedule_events, admin_required)
from business_promotions import register as register_promotions
register_promotions(app, db, promotion_models, admin_required, get_business_settings)
from native_forms import register as register_native_forms

from admin_security import register as register_admin_security
register_admin_security(app, db, admin_security_models, send_security_email,
    lambda: get_business_settings()['recovery_email'] or ADMIN_EMAIL)
from event_day import register as register_event_day
register_event_day(app, db, Event, Booking, Waiver, BusinessSetting, loyalty_models, booking_schedule_events, admin_required)

from client_portal import register_client_portal
get_current_client = register_client_portal(app, db, ClientAccount, ClientLoginCode, ClientRewardOwner, ClientEnquiry,
    Booking, get_business_settings, lambda *args: send_client_email(*args), booking_schedule_events, admin_required,
    send_security_email=send_security_email)
from booking_drafts import BookingDrafts
app.extensions['booking_drafts'] = BookingDrafts(app, db, BookingDraft, ClientAccount, get_current_client, admin_required)
register_email_change(app, db, ClientEmailChange, ClientAccount, ClientLoginCode, Waiver,
    [(Booking, Booking.email), (notification_models[1], notification_models[1].email),
     (creates_models[0], creates_models[0].email)], get_current_client, send_security_email)

from loyalty import register_loyalty
register_loyalty(app, db, loyalty_models, ClientAccount, Waiver, Participant, Event, Booking,
    EventMoodboardImage, MoodboardImage, get_current_client, admin_required,
    send_security_email, booking_schedule_events)

from client_notifications import register_notifications
register_notifications(app, db, notification_models, Booking, ClientAccount, ClientRewardOwner,
    get_current_client, get_business_settings, lambda *args: send_client_email(*args))
from booking_email_delivery import register as register_booking_email_delivery
register_booking_email_delivery(app, db, BookingEmailDelivery, Booking, notification_models[1], notification_models[0],
    booking_lifecycle_models[1], lambda booking: send_booking_request_confirmation(booking),
    lambda *args: send_client_email(*args), admin_required)

from business_tools import register_tools
register_tools(app, db, tool_models, Booking, ClientAccount, ClientEnquiry, Participant, loyalty_models, notification_models,
    get_current_client, admin_required, get_business_settings, lambda *args: send_client_email(*args), booking_schedule_events,
    SumupCheckout)

from sumup_invoices import register as register_sumup_invoices
register_sumup_invoices(app, db, BookingInvoice, Booking, admin_required, get_current_client, booking_schedule_events)
from invoice_documents import register as register_invoice_documents
register_invoice_documents(app, db, InvoiceDocument, BookingInvoice, Booking, ClientAccount, admin_required, get_current_client)
from booking_preparation_pack import register as register_booking_pack
register_booking_pack(app, db, BookingPreparationPack, BookingPackLibrary, BookingPackRevision, Booking, admin_required, get_current_client)
from sumup_checkout import register as register_sumup_checkout
register_sumup_checkout(app, db, SumupCheckout, Booking, tool_models[1], get_current_client, admin_required, get_business_settings)
from pos import register as register_pos
from pos_loyalty import PosLoyalty
pos_loyalty = PosLoyalty(app, db, loyalty_models, ClientAccount, Participant, Waiver, Event)
from pos_finances import PosLedger, register_refunds
app.extensions['pos_ledger'] = PosLedger(app, db, PosSale, PosRefund, Event)
from pos_staff import PosAccess
pos_access = PosAccess(app, db, pos_staff_models, admin_required)
app.extensions['pos_access'] = pos_access
from booking_extensions import BookingExtensions
app.extensions['booking_extensions'] = BookingExtensions(app, db, Booking, PosSale, get_business_settings, get_current_client)
pos_access.register()
from staff_return_to_work import register as register_return_to_work
register_return_to_work(app, db, return_to_work_models, pos_access, admin_required)
from portal_passkeys import register as register_passkeys
register_passkeys(app, db, PortalPasskey, PasskeyChallenge, ClientAccount, ClientLoginEvent, pos_staff_models[0], get_current_client)
register_pos(app, db, PosSale, Waiver, Participant, pos_access.required, PosProduct, send_client_email, pos_loyalty,
    save_waiver=save_waiver)

# Staff widgets are read-only. Only a fixed category and anonymous timer reach
# the device launcher. Event/venue information requires a separate authorised
# page because the booking publicity label does not certify a public venue.
from event_countdown import timing_payload
from pos_app_updates import register as register_pos_app_updates
register_pos_app_updates(app, admin_required)
from staff_widgets import register as register_staff_widgets
from staff_widget_readiness import readiness as widget_readiness

def widget_allowed(endpoint):
    if hasattr(g,'widget_device_grants'):
        if endpoint=='staff_check_rules' and g.widget_device_owner:return True
        from staff_permissions import required_area
        return required_area(endpoint,app.view_functions.get(endpoint)) in g.widget_device_grants
    return not session.get('pos_staff_id') or pos_access.allowed(endpoint)

def widget_today_catalog(day):
    catalog = app.extensions['event_till_timers'](app.extensions['pos_ledger'].events(), day.isoformat())
    # Internal provenance only; the summary handler never serializes these keys.
    return {'trading': {key: dict(row, _record_kind='trading', _record_id=int(key))
                        for key, row in catalog['trading'].items()},
            'bookings': [dict(row, _record_kind='booking', _record_id=row['booking_id'],
                              _record_index=row['index']) for row in catalog['bookings']]}

def widget_future_catalog(day):
    if widget_allowed('admin_bookings') or widget_allowed('event_day_dashboard'):
        for booking in Booking.query.filter_by(status='Accepted'):
            for index, event in enumerate(booking_schedule_events(booking)):
                try:
                    event_day = datetime.strptime(event.get('date', ''), '%Y-%m-%d').date()
                except (TypeError, ValueError):
                    continue
                if event_day > day:
                    yield dict(timing_payload(event_day, event.get('start_time'), event.get('finish_time')),
                               _record_kind='booking', _record_id=booking.id, _record_index=index)
    if widget_allowed('admin_events') or widget_allowed('event_day_dashboard'):
        for event in Event.query.filter(Event.event_date > day, Event.status != 'Archived', Event.booking_id.is_(None)):
            yield dict(timing_payload(event.event_date, event.start_time, event.finish_time),
                       _record_kind='trading', _record_id=event.id)

def widget_event_detail(row, *, include_address):
    """Recheck the existing booking/public-event grants before showing logistics."""
    booking_allowed = widget_allowed('admin_bookings') or widget_allowed('event_day_dashboard')
    event_allowed = widget_allowed('admin_events') or widget_allowed('event_day_dashboard')
    kind = row.get('_record_kind')
    if kind == 'trading':
        event = db.session.get(Event, row.get('_record_id'))
        if not event or event.status == 'Archived':
            return None
        if not event.booking_id:
            if not event_allowed:
                return None
            return dict(kind='public_event', _event_key=f'e:{event.id}', _day=event.event_date.isoformat() if event.event_date else '',
                        **(dict(title=event.name, address=event.event_address or '',
                        date=event.event_date) if include_address else {}))
        booking_id, index = event.booking_id, (event.booking_day_number or 1)-1
    elif kind == 'booking':
        event = None
        booking_id, index = row.get('_record_id'), row.get('_record_index')
    else:
        return None
    if not booking_allowed and not (event is not None and event_allowed):
        return None
    booking = db.session.get(Booking, booking_id)
    days = booking_schedule_events(booking) if booking and booking.status == 'Accepted' else []
    if not isinstance(index, int) or not 0 <= index < len(days):
        return None
    day = days[index]
    public = day.get('publicity_type') == 'Public'
    # Internal event-key metadata: this is not returned as launcher JSON.
    scope = dict(_event_key=f'b:{booking_id}:{index}', _booking_id=booking_id,
                 _single_day=len(days)==1, _day=day.get('date'), _event_type=day.get('event_type') or '')
    if not booking_allowed:
        # The public-event permission does not grant access to private bookings.
        if not public:
            return None
        return dict(kind='public_event', **scope, **(dict(title=event.name, address=event.event_address or '',
                    date=event.event_date) if include_address else {}))
    return dict(kind='public_booking' if public else 'private_booking', **scope,
                **(dict(title=day.get('event_type') or 'Confirmed booking',
                        address=day.get('event_address') or '', date=day.get('date'))
                   if include_address else {}))

def widget_checklists(detail, *, include_links=False):
    return widget_readiness(app, db, equipment_models, Booking, detail,
                            allowed=widget_allowed, include_links=include_links)

register_staff_widgets(app, admin_required, widget_today_catalog, widget_future_catalog, widget_event_detail,
                       widget_checklists)

from staff_widget_devices import define_model as define_widget_device, register as register_widget_devices
StaffWidgetDevice=define_widget_device(db)
register_widget_devices(app,db,StaffWidgetDevice,pos_access,admin_required,app.extensions['staff_widget_build_summary'])

from staff_widget_modules import register as register_widget_modules
register_widget_modules(app, admin_required, widget_today_catalog, widget_future_catalog, widget_event_detail,
                        widget_checklists, widget_allowed, pos_access, db, Event)

from event_progress import define_model as define_event_progress, register as register_event_progress
EventProgress, EventPaintAdjustment = define_event_progress(db)
register_event_progress(app, db, EventProgress, EventPaintAdjustment, Event, Booking, PosSale, loyalty_models[2],
                        booking_original_schedule, booking_schedule_events, admin_required)
from event_display import define_model as define_event_display, register as register_event_display
EventDisplaySettings = define_event_display(db)
register_event_display(app, db, Event, Booking, EventProgress, PosProduct, EventDisplaySettings, booking_schedule_events,
                       get_business_settings, saved_event_moodboard_images, admin_required)
from pos_receipt_templates import register as register_pos_receipt_templates
register_pos_receipt_templates(app, db, BusinessSetting, admin_required)
from pos import reader_transaction as pos_reader_transaction
register_refunds(app, db, PosSale, PosRefund, pos_access.required, pos_reader_transaction, send_client_email)
from pos_operations import register as register_pos_operations
register_pos_operations(app, db, pos_operation_models, PosSale, Waiver, pos_access, app.extensions['pos_ledger'], BookingCashup=BookingCashup)
from sumup_invoice_sync import register as register_sumup_invoice_sync
register_sumup_invoice_sync(app, db, BookingInvoice, Booking, tool_models[1], admin_required,
    booking_lifecycle_models[0])
from google_calendar_sync import register as register_google_calendar_sync
register_google_calendar_sync(app, db, BusinessSetting, Booking, booking_schedule_events, get_business_settings, admin_required)
from booking_cashup import register as register_booking_cashup
from pitch_fees import register as register_pitch_fees
register_pitch_fees(app, db, PitchFeeAllocation, CashMovement, Event, booking_original_schedule, Booking, PitchFeeDeadline, PitchFeeCorrection, admin_required)
from pitch_fee_documents import register as register_pitch_fee_documents
register_pitch_fee_documents(app, db, PitchFeeDocument, CashMovement, PitchFeeAllocation, Event, admin_required)
from cash_journal import register as register_cash_journal
register_cash_journal(app, db, CashMovement, BookingCashup, BusinessSetting, TillDenominationRecord,
    EventFloatOutcome, admin_required, Event, Booking, tool_models[1], booking_original_schedule, PitchFeeAllocation)
from staff_timesheets import register as register_staff_timesheets
register_staff_timesheets(app, db, staff_time_models, Event, Booking, booking_schedule_events, admin_required)
register_booking_cashup(app, db, BookingCashup, Booking, booking_schedule_events, admin_required)
from cashup_invoice_payments import register as register_cashup_invoice_payments
register_cashup_invoice_payments(app, db, BookingCashup, Booking, tool_models[1], booking_schedule_events, admin_required, CashReceiptAllocation)
from daily_handovers import register as register_daily_handovers
register_daily_handovers(app, db, DailyHandover, Booking, booking_schedule_events, admin_required, BookingCashup, staff_time_models)
from daily_operations import register as register_daily_operations
register_daily_operations(app, db, Booking, DailyHandover, BookingCashup, booking_schedule_events)
from booking_deletion import register as register_booking_deletion
register_booking_deletion(app, db, Booking, admin_required)
from historical_finances import register as register_historical_finances
register_historical_finances(app, db, BookingFinancialCorrection, Booking, tool_models[1], notification_models[0], SumupCheckout, booking_schedule_events, admin_required)

from booking_requests import register as register_booking_requests
register_booking_requests(app, db, BookingRequest, Booking, ClientEnquiry, get_current_client,
    admin_required, get_business_settings, lambda *args: send_client_email(*args), booking_schedule_events)
from client_features import register as register_client_features
register_client_features(app, db, ClientEmailPreference, Booking, BookingInvoice, BookingRequest,
    get_current_client, booking_schedule_events)
from booking_messages import register as register_booking_messages
register_booking_messages(app, db, BookingMessage, BookingMessageAttachment, Booking, BookingRequest, get_current_client, admin_required)
app.extensions['portal_booking_change_model'] = notification_models[0]
app.extensions['availability_block_model'] = tool_models[2]
from booking_lifecycle import register as register_booking_lifecycle
register_booking_lifecycle(app, db, booking_lifecycle_models, Booking, Event, notification_models[0],
    BookingMessage, BookingRequest, tool_models[1], get_current_client, admin_required,
    booking_schedule_events, ADMIN_EMAIL, lambda *args: send_client_email(*args), get_business_settings,
    BookingInvoice, InvoiceDocument, booking_original_schedule)
from portal_experience import register as register_portal_experience
register_portal_experience(app, db, PortalRead, Booking, ClientAccount, Waiver, BookingMessage, BookingRequest,
    notification_models[0], notification_models[1], tool_models[1], native_form_models[0], native_form_models[1],
    booking_lifecycle_models, get_current_client, admin_required, ClientEnquiry, tool_models[3], BookingInvoice,
    InvoiceDocument, tool_models[6], (Participant, loyalty_models[3], LegacyWaiver))
from waiver_renewals import register as register_waiver_renewals
register_waiver_renewals(app, db, WaiverRenewal, Participant, LegacyWaiver, loyalty_models[3], loyalty_models[1], admin_required, save_waiver, get_business_settings)
from record_imports import register as register_record_imports
register_record_imports(app, db, record_import_models, ClientAccount, Booking, LegacyWaiver, admin_required)

from kiosk import register as register_kiosk
register_kiosk(app, db, KioskSession, BusinessSetting, Event, Waiver, get_current_client,
    admin_required, waiver_event, create_waiver, Participant, ClientAccount, ClientLoginCode, loyalty_models[3],
    send_security_email)

app.extensions['booking_schedule'] = booking_schedule_events
register_native_forms(app, db, native_form_models, ClientAccount, Booking, get_current_client, admin_required,
    lambda *args: send_client_email(*args), Waiver)
from staff_reports import register as register_staff_reports
register_staff_reports(app, db, staff_report_models, admin_required)

@app.get('/privacy')
def privacy_policy():
    return render_template('privacy_policy.html')


from phone_push import register as register_phone_push
from email_media import register as register_email_media
register_email_media(app, db, EmailMedia, admin_required)
from email_layout import register as register_email_layout
register_email_layout(app, db, BusinessSetting, EmailMedia, get_business_settings, admin_required)
register_phone_push(app, db, phone_push_models, Booking, get_current_client, admin_required)
from admin_client_profiles import register as register_admin_client_profiles
register_admin_client_profiles(app, db, AdminClientNote, ClientAccount, Booking, Waiver, Participant,
    BookingMessage, ClientEnquiry, ClientRewardOwner, BookingInvoice, loyalty_models, admin_required)
from participant_photos import register as register_participant_photos
register_participant_photos(app, db, ParticipantPhoto, Participant, ClientAccount, loyalty_models[3],
    get_current_client, admin_required)

from communications import register as register_communications
register_communications(app, db, Booking, BookingMessage, notification_models[1], marketing_models,
    get_business_settings, admin_required, ClientEnquiry, ClientAccount, tool_models[3])

from public_website import register as register_public_website
from website_pages import register as register_website_pages
register_website_pages(app, db, BusinessSetting, admin_required)
from photo_library import register as register_photo_library
register_photo_library(app, db, photo_library_models, native_form_models, get_current_client, admin_required)
register_public_website(app)
from email_presets import register as register_email_presets
register_email_presets(app, db, BusinessSetting, EmailMedia, get_business_settings, admin_required)
from website_enquiries import register as register_website_enquiries
register_website_enquiries(app, db, website_enquiry_models, get_business_settings,
                          lambda *args: send_client_email(*args), admin_required)
from website_reports import register as register_website_reports
register_website_reports(app, db, website_report_model, admin_required)
from qr_analytics import register as register_qr_analytics
register_qr_analytics(app, db, qr_models, admin_required)
from report_targets import register as register_report_targets
register_report_targets(app, db, BusinessSetting, Booking, Waiver, tool_models[1], qr_models[1], admin_required)
from equipment_checklist import register as register_equipment
register_equipment(app, db, equipment_models, admin_required, Booking)

from enquiry_automation import register as register_enquiry_automation
register_enquiry_automation(app, db, website_enquiry_models[1], tool_models[3], notification_models[1], get_business_settings, lambda *args: send_client_email(*args))
from automated_emails import define_models as define_automated_email_models, register as register_automated_emails
automated_email_models = define_automated_email_models(db)
register_automated_emails(app, db, automated_email_models, BusinessSetting, Booking, website_enquiry_models[0],
    ClientEnquiry, ClientAccount, tool_models[3], WeddingFollowup, get_business_settings,
    lambda *args: send_client_email(*args), admin_required)

from wedding_followups import register as register_wedding_followups
register_wedding_followups(app, db, WeddingFollowup, native_form_models[1], marketing_models[0],
                          get_business_settings, lambda *args: send_client_email(*args), BusinessSetting, admin_required)

from cl_creates import register as register_creates
from creates_collection import register as register_creates_collection
register_creates_collection(app, db, CreatesCollectionSlot, creates_models[0], admin_required)
register_creates(app, db, creates_models, BusinessSetting, admin_required, lambda *args: send_client_email(*args), get_current_client, get_business_settings)
from income_report import register as register_income_report
register_income_report(app, db, IncomeReceipt, Booking, tool_models[1], PosSale, PosRefund, BookingCashup,
                       creates_models[0], MoodboardOrder, admin_required)
from shared_calendar import register as register_shared_calendar
register_shared_calendar(app, db, BusinessSetting, Booking, tool_models[2], CreatesCollectionSlot,
    creates_models[0], booking_schedule_events, get_business_settings, admin_required)
from admin_client_timeline import register as register_client_timeline
register_client_timeline(app, db, ClientAccount, Booking, BookingMessage, ClientEnquiry, BookingInvoice,
                         tool_models[1], creates_models[0], creates_models[1], admin_required,
                         Waiver=Waiver, Sale=PosSale, Refund=PosRefund, OutgoingEmail=OutgoingEmail)

from booking_import import register as register_booking_import
register_booking_import(app, db, Booking, tool_models[1], admin_required)
from booking_edit import register as register_booking_edit
register_booking_edit(app, db, Booking, Event, admin_required, booking_original_schedule, get_business_settings)
from booking_terms import register as register_booking_terms
register_booking_terms(app, db, BusinessSetting, admin_required)
from booking_on_behalf import register as register_booking_on_behalf
register_booking_on_behalf(app, db, Booking, get_current_client, booking_schedule_events, get_business_settings,
                          claim_booking_code, notify_booking_referral_claim)
from booking_access import register as register_booking_access
register_booking_access(app, db, BookingAccess, Booking, ClientAccount, admin_required, get_business_settings)
from outgoing_emails import register as register_outgoing_emails
register_outgoing_emails(app, db, OutgoingEmail, admin_required)
from payment_reconciliation import register as register_payment_reconciliation
register_payment_reconciliation(app, db, PaymentReconciliation)


from workflow_email_service import define_models as define_workflow_models, register as register_workflow_emails
workflow_email_models = define_workflow_models(db)
_workflow_sources = [Booking,ClientAccount,ClientEnquiry,Waiver,BookingMessage,BookingInvoice,PosSale,PosRefund,
    BookingRewardHistory,website_enquiry_models[0],tool_models[1],tool_models[3],booking_lifecycle_models[1],
    booking_lifecycle_models[2],native_form_models[1],db._giveaway_voucher,loyalty_models[2],creates_models[0]]
register_workflow_emails(app,db,workflow_email_models,{model.__name__:model for model in _workflow_sources},
    get_business_settings,lambda *args:send_client_email(*args),admin_required)

from staff_event_checks import define_models as define_staff_check_models, register as register_staff_checks
staff_check_models = define_staff_check_models(db)
register_staff_checks(app, db, staff_check_models, staff_time_models, equipment_models,
                      get_business_settings, lambda *args: send_client_email(*args), admin_required)

from document_reviews import register as register_document_reviews
register_document_reviews(app, db, BusinessSetting, admin_required)

from editor_workspace import can_open_event_printables, register as register_editor_workspace
register_editor_workspace(app, admin_required, native_form_models[0], workflow_email_models[0],
                          automated_email_models[0], Event, marketing_models[1], qr_models[0], MoodboardImage)


from database_migrations import link_waiver_events, register as register_migrations, upgrade_email_history, upgrade_legacy_schema


def migrate_legacy_database():
    db.create_all()
    upgrade_legacy_schema(db, BookingPreparationPack, BookingPackLibrary, rewards_module.init_db)


def migrate_operational_records():
    from cashup_invoice_payments import backfill_allocations
    from sumup_checkout import ensure_schema as ensure_booking_checkout_schema

    db.create_all()
    with db.engine.begin() as connection:
        link_waiver_events(connection)
        upgrade_email_history(connection, OutgoingEmail.__table__)
    ensure_booking_checkout_schema(db)
    backfill_allocations(db, BookingCashup, tool_models[1], CashReceiptAllocation)


def initialize_creates_library():
    app.extensions['initialize_collection_slots']()
    app.extensions['initialize_creates_examples']()


def migrate_automated_emails():
    for model in automated_email_models:
        model.__table__.create(db.engine, checkfirst=True)


def migrate_workflow_emails():
    with db.engine.begin() as connection:
        for model in workflow_email_models:
            model.__table__.create(connection, checkfirst=True)


def migrate_staff_event_readiness():
    from sqlalchemy import inspect
    with db.engine.begin() as connection:
        existing = {item['name'] for item in inspect(connection).get_columns('event')}
        if 'start_time' not in existing:
            connection.exec_driver_sql('ALTER TABLE event ADD COLUMN start_time TIME')
        staff_columns = {item['name'] for item in inspect(connection).get_columns('staff_member')}
        if 'alert_email' not in staff_columns:
            connection.exec_driver_sql('ALTER TABLE staff_member ADD COLUMN alert_email VARCHAR(254)')
            connection.exec_driver_sql('CREATE UNIQUE INDEX uq_staff_member_alert_email ON staff_member (alert_email)')
        assignment_columns = {item['name'] for item in inspect(connection).get_columns('staff_assignment')}
        for field in ('planned_start', 'planned_finish'):
            if field not in assignment_columns:
                connection.exec_driver_sql(f'ALTER TABLE staff_assignment ADD COLUMN {field} TIME')
        for model in staff_check_models:
            model.__table__.create(connection, checkfirst=True)


def migrate_staff_check_selections():
    from sqlalchemy import inspect
    with db.engine.begin() as connection:
        columns = {item['name'] for item in inspect(connection).get_columns('staff_check_rule')}
        for field in ('recipient_ids', 'checklist_keys'):
            if field not in columns:
                connection.exec_driver_sql(f'ALTER TABLE staff_check_rule ADD COLUMN {field} JSON')


def migrate_till_event_finish():
    from sqlalchemy import inspect
    with db.engine.begin() as connection:
        columns = {item['name'] for item in inspect(connection).get_columns('event')}
        if 'finish_time' not in columns:
            connection.exec_driver_sql('ALTER TABLE event ADD COLUMN finish_time TIME')


def migrate_pos_variation_stock():
    from sqlalchemy import inspect
    with db.engine.begin() as connection:
        if 'variation_stock_json' not in {column['name'] for column in inspect(connection).get_columns('pos_product')}:
            connection.exec_driver_sql('ALTER TABLE pos_product ADD COLUMN variation_stock_json TEXT')


def migrate_pos_variation_prices():
    from sqlalchemy import inspect
    with db.engine.begin() as connection:
        if 'variation_prices_json' not in {column['name'] for column in inspect(connection).get_columns('pos_product')}:
            connection.exec_driver_sql('ALTER TABLE pos_product ADD COLUMN variation_prices_json TEXT')


def migrate_pos_product_archive():
    from sqlalchemy import inspect
    with db.engine.begin() as connection:
        if 'archived_at' not in {column['name'] for column in inspect(connection).get_columns('pos_product')}:
            connection.exec_driver_sql('ALTER TABLE pos_product ADD COLUMN archived_at TIMESTAMP')


def migrate_participant_allergy():
    from sqlalchemy import inspect
    with db.engine.begin() as connection:
        columns = {column['name'] for column in inspect(connection).get_columns('participant')}
        for field, sql_type in (('allergy_status', 'VARCHAR(3)'), ('allergy_details', 'VARCHAR(250)'), ('allergy_consent_version', 'VARCHAR(30)')):
            if field not in columns:
                connection.exec_driver_sql(f'ALTER TABLE participant ADD COLUMN {field} {sql_type}')


def migrate_report_history_baseline():
    """Record each existing booking's current report state at upgrade time."""
    from decimal import Decimal
    Activity = booking_lifecycle_models[0]
    recorded = {bid for (bid,) in db.session.query(Activity.booking_id).filter(Activity.role == 'report')}
    for booking in Booking.query.yield_per(250):
        if booking.id in recorded:
            continue
        db.session.add(Activity(booking_id=booking.id, actor='System', role='report',
            details=json.dumps({'Status': {'before': None, 'after': booking.status},
                'Estimated total': {'before': None, 'after': str(Decimal(booking.total_event_cost or 0) + Decimal(booking.travel_charge or 0))}})))


def migrate_pos_order_cancellation():
    from sqlalchemy import inspect
    with db.engine.begin() as connection:
        columns = {column['name'] for column in inspect(connection).get_columns('pos_sale')}
        for field, sql_type in (('order_cancelled_at', 'TIMESTAMP'), ('order_cancelled_by', 'VARCHAR(255)')):
            if field not in columns:
                connection.exec_driver_sql(f'ALTER TABLE pos_sale ADD COLUMN {field} {sql_type}')


def migrate_event_display_starting_soon():
    from sqlalchemy import inspect
    with db.engine.begin() as connection:
        if 'starting_soon_minutes' not in {c['name'] for c in inspect(connection).get_columns('event_display_settings')}:
            connection.exec_driver_sql('ALTER TABLE event_display_settings ADD COLUMN starting_soon_minutes INTEGER NOT NULL DEFAULT 15')

 
def migrate_event_display_advanced_settings():
    from sqlalchemy import inspect
    with db.engine.begin() as connection:
        columns = {c['name'] for c in inspect(connection).get_columns('event_display_settings')}
        for field,definition in (
            ('show_times','BOOLEAN NOT NULL DEFAULT TRUE'),
            ('show_countdown','BOOLEAN NOT NULL DEFAULT TRUE'),
            ('show_prices_outside_session','BOOLEAN NOT NULL DEFAULT TRUE'),
            ('show_designs_outside_session','BOOLEAN NOT NULL DEFAULT TRUE'),
            ('layout',"VARCHAR(20) NOT NULL DEFAULT 'balanced'"),
            ('status_messages_json',"TEXT NOT NULL DEFAULT '{}'"),
        ):
            if field not in columns:
                connection.exec_driver_sql(f'ALTER TABLE event_display_settings ADD COLUMN {field} {definition}')


def migrate_pitch_fee_tracker():
    from sqlalchemy import inspect
    with db.engine.begin() as connection:
        columns = {c['name'] for c in inspect(connection).get_columns('cash_movement')}
        for field, definition in (('payment_date', 'DATE'), ('payment_method', 'VARCHAR(30)')):
            if field not in columns:
                connection.exec_driver_sql(f'ALTER TABLE cash_movement ADD COLUMN {field} {definition}')
    PitchFeeAllocation.__table__.create(db.engine, checkfirst=True)


def migrate_event_waiver_mode():
    from sqlalchemy import inspect
    with db.engine.begin() as connection:
        if 'waiver_mode' not in {c['name'] for c in inspect(connection).get_columns('event_display_settings')}:
            connection.exec_driver_sql("ALTER TABLE event_display_settings ADD COLUMN waiver_mode VARCHAR(12) NOT NULL DEFAULT 'automatic'")


def migrate_marketing_withdrawal_audit():
    from sqlalchemy import inspect
    with db.engine.begin() as connection:
        columns = {c['name'] for c in inspect(connection).get_columns('marketing_preference')}
        for field, definition in (('withdrawal_source','VARCHAR(30)'), ('withdrawal_channel','VARCHAR(30)'), ('withdrawal_actor','VARCHAR(200)')):
            if field not in columns:
                connection.exec_driver_sql(f'ALTER TABLE marketing_preference ADD COLUMN {field} {definition}')


def migrate_planning_calendar_entries():
    from sqlalchemy import inspect
    with db.engine.begin() as connection:
        columns={c['name'] for c in inspect(connection).get_columns('availability_block')}
        for field,definition in (('contact_name','VARCHAR(200)'),('contact_email','VARCHAR(255)'),('expires_at','TIMESTAMP'),('converted_booking_id','INTEGER')):
            if field not in columns:
                connection.exec_driver_sql(f'ALTER TABLE availability_block ADD COLUMN {field} {definition}')


register_migrations(app, db, (
    ('0001_legacy_schema', migrate_legacy_database),
    ('0002_operational_records', migrate_operational_records),
    ('0003_creates_library', initialize_creates_library),
    ('0004_automated_emails', migrate_automated_emails),
    ('0005_workflow_emails', migrate_workflow_emails),
    ('0006_staff_event_readiness', migrate_staff_event_readiness),
    ('0007_staff_check_selections', migrate_staff_check_selections),
    ('0008_till_event_finish', migrate_till_event_finish),
    ('0006_event_progress', lambda: EventProgress.__table__.create(db.engine, checkfirst=True)),
    ('0007_painted_count_audit', lambda: EventPaintAdjustment.__table__.create(db.engine, checkfirst=True)),
    ('0009_pos_variation_stock', migrate_pos_variation_stock),
    ('0010_pos_variation_prices', migrate_pos_variation_prices),
    ('0011_pos_product_archive', migrate_pos_product_archive),
    ('0012_participant_allergy', migrate_participant_allergy),
    ('0013_report_history_baseline', migrate_report_history_baseline),
    ('0014_pos_order_cancellation', migrate_pos_order_cancellation),
    # The participant photo model may have been introduced after older installations
    # already completed 0001/0002 (the only create_all revisions).
    ('0015_participant_photos', lambda: ParticipantPhoto.__table__.create(db.engine, checkfirst=True)),
    ('0016_staff_widget_devices', lambda: StaffWidgetDevice.__table__.create(db.engine, checkfirst=True)),
    ('0017_event_float_outcomes', lambda: EventFloatOutcome.__table__.create(db.engine, checkfirst=True)),
    ('0018_calendar_block_history', lambda: app.extensions['calendar_block_change_model'].__table__.create(db.engine, checkfirst=True)),
    ('0019_event_display_settings', lambda: EventDisplaySettings.__table__.create(db.engine, checkfirst=True)),
    ('0020_event_display_starting_soon', migrate_event_display_starting_soon),
    ('0021_event_display_advanced_settings', migrate_event_display_advanced_settings),
    ('0022_pitch_fee_tracker', migrate_pitch_fee_tracker),
    ('0023_pitch_fee_documents', lambda: PitchFeeDocument.__table__.create(db.engine, checkfirst=True)),
    ('0024_pitch_fee_deadlines', lambda: PitchFeeDeadline.__table__.create(db.engine, checkfirst=True)),
    ('0025_pitch_fee_corrections', lambda: PitchFeeCorrection.__table__.create(db.engine, checkfirst=True)),
    ('0026_event_waiver_mode', migrate_event_waiver_mode),
    ('0027_staff_return_to_work', lambda: [model.__table__.create(db.engine, checkfirst=True) for model in return_to_work_models]),
    ('0028_waiver_renewals', lambda: WaiverRenewal.__table__.create(db.engine, checkfirst=True)),
    ('0029_event_pack_versions', lambda: BookingPackRevision.__table__.create(db.engine, checkfirst=True)),
    ('0030_marketing_withdrawal_audit', migrate_marketing_withdrawal_audit),
    ('0031_planning_calendar_entries', migrate_planning_calendar_entries),
))


if __name__ == '__main__':
    app.run(debug=os.getenv('FLASK_DEBUG', '').lower() in ('1', 'true'))
