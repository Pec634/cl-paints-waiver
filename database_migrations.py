"""Explicit, forward-only application database upgrades."""
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path

import click
from sqlalchemy import Column, DateTime, MetaData, String, Table, inspect, select

from client_notifications import ensure_notification_schema
from cl_creates import ensure_schema as ensure_creates_schema
from kiosk import ensure_schema as ensure_kiosk_schema
from photo_library import ensure_schema as ensure_photo_library_schema
from website_enquiries import ensure_schema as ensure_website_enquiry_schema


MIGRATIONS = Table('portal_schema_revision', MetaData(),
    Column('revision', String(40), primary_key=True),
    Column('applied_at', DateTime, nullable=False))


def transient_database(engine):
    return engine.dialect.name == 'sqlite' and engine.url.database in (None, '', ':memory:')


@contextmanager
def migration_lock(engine):
    if engine.dialect.name == 'postgresql':
        with engine.connect().execution_options(isolation_level='AUTOCOMMIT') as connection:
            if not connection.exec_driver_sql('SELECT pg_try_advisory_lock(822314205)').scalar_one():
                raise click.ClickException('A portal database upgrade is already running.')
            try:
                yield
            finally:
                connection.exec_driver_sql('SELECT pg_advisory_unlock(822314205)')
        return
    if transient_database(engine):
        yield
        return
    lock_path = Path(engine.url.database + '.migration-lock')
    with lock_path.open('a+b') as file:
        if file.tell() == 0:
            file.write(b'0')
            file.flush()
        file.seek(0)
        try:
            try:
                import fcntl
            except ImportError:
                import msvcrt
                msvcrt.locking(file.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                fcntl.flock(file.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            raise click.ClickException('A portal database upgrade is already running.') from None
        yield


def applied_revisions(engine):
    if engine.dialect.name == 'sqlite' and not transient_database(engine) and not Path(engine.url.database).is_file():
        return set()
    if not inspect(engine).has_table(MIGRATIONS.name):
        return set()
    with engine.connect() as connection:
        return set(connection.scalars(select(MIGRATIONS.c.revision)))


def register(app, db, revisions):
    def upgrade():
        with migration_lock(db.engine):
            MIGRATIONS.create(db.engine, checkfirst=True)
            applied = applied_revisions(db.engine)
            for revision, migrate in revisions:
                if revision in applied:
                    continue
                migrate()
                db.session.commit()
                with db.engine.begin() as connection:
                    connection.execute(MIGRATIONS.insert().values(
                        revision=revision, applied_at=datetime.now(timezone.utc).replace(tzinfo=None)))
                yield revision

    @app.cli.command('db-upgrade')
    def db_upgrade():
        """Apply pending schema revisions before starting the web service."""
        updated = list(upgrade())
        click.echo('Applied ' + ', '.join(updated) if updated else 'Database is up to date.')

    def check_schema():
        applied = applied_revisions(db.engine)
        pending = [revision for revision, _ in revisions if revision not in applied]
        if pending:
            raise click.ClickException('Pending database revisions: ' + ', '.join(pending))

    @app.cli.command('db-check')
    def db_check():
        """Check migration status without altering the database."""
        check_schema()
        click.echo('Database is up to date.')

    @app.cli.command('release-check')
    def release_check():
        """Check the migrated database and smoke-test the admin cash pages."""
        check_schema()
        if not inspect(db.engine).has_table('participant_photo'):
            raise click.ClickException('The participant photo table is missing from the release database.')
        client = app.test_client()
        with client.session_transaction() as state:
            state['admin_authenticated'] = True
        for path in ('/admin/dashboard', '/admin/cash-movements'):
            response = client.get(path)
            expected = b'/admin/cash-movements#event-float-outcome' if path == '/admin/dashboard' else b'id="event-float-outcome"'
            if response.status_code != 200 or expected not in response.data:
                raise click.ClickException(f'Release smoke check failed for {path} (HTTP {response.status_code}).')
            click.echo(f'{path} passed.')

    # Standalone in-memory applications, including fixtures, have no persisted state to migrate.
    with app.app_context():
        if transient_database(db.engine):
            list(upgrade())


def link_waiver_events(connection):
    schema = inspect(connection)
    if 'event_id' not in {column['name'] for column in schema.get_columns('waiver')}:
        connection.exec_driver_sql('ALTER TABLE waiver ADD COLUMN event_id INTEGER REFERENCES event(id) ON DELETE SET NULL')
    connection.exec_driver_sql('CREATE INDEX IF NOT EXISTS ix_waiver_event_id ON waiver (event_id)')
    connection.exec_driver_sql('''
        UPDATE waiver SET event_id = (
            SELECT MIN(event.id) FROM event
            WHERE event.name = waiver.event_name AND event.event_date = waiver.event_date
            HAVING COUNT(*) = 1
        ) WHERE event_id IS NULL AND event_date IS NOT NULL
    ''')


def upgrade_email_history(connection, table):
    from outgoing_emails import redact_security_history

    if 'delivery_key' not in {column['name'] for column in inspect(connection).get_columns('outgoing_email')}:
        connection.exec_driver_sql('ALTER TABLE outgoing_email ADD COLUMN delivery_key VARCHAR(32)')
    connection.exec_driver_sql('CREATE INDEX IF NOT EXISTS ix_outgoing_email_delivery_key ON outgoing_email (delivery_key)')
    redact_security_history(connection, table)


def upgrade_legacy_schema(db, BookingPreparationPack, BookingPackLibrary, init_rewards):
    ensure_website_enquiry_schema(db)
    from booking_preparation_pack import ensure_schema as ensure_booking_pack_schema
    ensure_booking_pack_schema(db, BookingPreparationPack, BookingPackLibrary)
    from portal_passkeys import ensure_schema as ensure_passkey_schema
    ensure_passkey_schema(db)
    with db.engine.begin() as connection:
        schema = inspect(connection)
        if 'content_digest' not in {column['name'] for column in schema.get_columns('moodboard_image')}:
            connection.exec_driver_sql('ALTER TABLE moodboard_image ADD COLUMN content_digest VARCHAR(64)')
            connection.exec_driver_sql('CREATE UNIQUE INDEX IF NOT EXISTS ix_moodboard_digest ON moodboard_image (content_digest)')
        if 'responsible_account_id' not in {column['name'] for column in schema.get_columns('waiver')}:
            connection.exec_driver_sql('ALTER TABLE waiver ADD COLUMN responsible_account_id INTEGER REFERENCES client_account(id)')
            connection.exec_driver_sql('CREATE INDEX IF NOT EXISTS ix_waiver_responsible_account_id ON waiver (responsible_account_id)')
        if 'email_changed_at' not in {column['name'] for column in schema.get_columns('client_account')}:
            connection.exec_driver_sql('ALTER TABLE client_account ADD COLUMN email_changed_at TIMESTAMP')
        block_columns = {column['name'] for column in schema.get_columns('availability_block')}
        if 'kind' not in block_columns:
            connection.exec_driver_sql("ALTER TABLE availability_block ADD COLUMN kind VARCHAR(24) NOT NULL DEFAULT 'unavailable'")
        if 'client_id' not in block_columns:
            connection.exec_driver_sql('ALTER TABLE availability_block ADD COLUMN client_id INTEGER REFERENCES client_account(id)')
    ensure_notification_schema(db)
    from pos import ensure_schema as ensure_pos_schema
    ensure_pos_schema(db)
    from staff_timesheets import ensure_schema as ensure_staff_time_schema
    ensure_staff_time_schema(db)
    from moodboard_payments import ensure_schema as ensure_moodboard_payment_schema
    ensure_moodboard_payment_schema(db)
    from booking_birth_dates import ensure_nullable_dob
    ensure_nullable_dob(db)
    ensure_creates_schema(db)
    ensure_photo_library_schema(db)
    ensure_kiosk_schema(db)
    if 'event_id' not in {column['name'] for column in inspect(db.engine).get_columns('cash_movement')}:
        with db.engine.begin() as connection:
            connection.exec_driver_sql('ALTER TABLE cash_movement ADD COLUMN event_id INTEGER REFERENCES event(id)')
    event_columns = {
        column["name"]
        for column in inspect(db.engine).get_columns("event")
    }
    event_column_migrations = {
        "booking_id": "INTEGER REFERENCES booking(id)",
        "booking_day_number": "INTEGER",
        "event_address": "TEXT",
    }
    with db.engine.begin() as connection:
        for column_name, column_definition in event_column_migrations.items():
            if column_name not in event_columns:
                connection.exec_driver_sql(
                    f"ALTER TABLE event ADD COLUMN {column_name} {column_definition}"
                )
        connection.exec_driver_sql(
            "CREATE UNIQUE INDEX IF NOT EXISTS uq_event_booking_day "
            "ON event (booking_id, booking_day_number)"
        )

    waiver_columns = {
        column["name"]
        for column in inspect(db.engine).get_columns("waiver")
    }

    if "event_date" not in waiver_columns:
        with db.engine.begin() as connection:
            connection.exec_driver_sql(
                "ALTER TABLE waiver ADD COLUMN event_date DATE"
            )
            connection.exec_driver_sql(
                """
                UPDATE waiver
                SET event_date = (
                    SELECT MIN(event_record.event_date)
                    FROM event AS event_record
                    WHERE event_record.name = waiver.event_name
                    HAVING COUNT(DISTINCT event_record.event_date) = 1
                )
                WHERE event_date IS NULL
                """
            )

    booking_columns = {
        column["name"]
        for column in inspect(db.engine).get_columns("booking")
    }

    booking_column_migrations = {
        "business_name": "VARCHAR(200)",
        "single_date": "BOOLEAN NOT NULL DEFAULT TRUE",
        "job_title": "VARCHAR(120)",
        "ethnicity_detail": "VARCHAR(150)",
        "event_schedule": "TEXT",
        "company_signature": "VARCHAR(200)",
        "travel_charge": "NUMERIC(10, 2) NOT NULL DEFAULT 0",
        "total_event_cost": "NUMERIC(10, 2) NOT NULL DEFAULT 0",
        "internal_notes": "TEXT",
        "referral_verified": "BOOLEAN",
    }

    with db.engine.begin() as connection:
        for column_name, column_definition in booking_column_migrations.items():
            if column_name not in booking_columns:
                connection.exec_driver_sql(
                    f"ALTER TABLE booking ADD COLUMN {column_name} {column_definition}"
                )
        connection.exec_driver_sql(
            "UPDATE booking SET status = 'Under Review' WHERE status = 'New'"
        )
    init_rewards()
