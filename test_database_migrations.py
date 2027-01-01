from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory
import os
import sqlite3
import subprocess
import sys
import unittest

from restore_database import restore, validate
from database_migrations import link_waiver_events
from sqlalchemy import create_engine


class DatabaseMigrationTest(unittest.TestCase):
    def test_explicit_sqlite_upgrade_redacts_old_email_and_restores_backup(self):
        with TemporaryDirectory(prefix='cl-paints-migration-') as folder:
            database = Path(folder) / 'portal.db'
            snapshot = Path(folder) / 'snapshot.db'
            previous = Path(folder) / 'previous-release.db'
            env = dict(os.environ, DATABASE_URL='sqlite:///' + database.as_posix(), PYTHON_DOTENV_DISABLED='1')

            def command(name):
                return subprocess.run([sys.executable, '-B', '-m', 'flask', '--app', 'app', name],
                                      env=env, text=True, capture_output=True, timeout=45)

            pending = command('db-check')
            self.assertNotEqual(pending.returncode, 0)
            self.assertIn('Pending database revisions', pending.stderr)
            self.assertFalse(database.exists())
            self.assertNotEqual(command('release-check').returncode, 0)
            first = command('db-upgrade')
            self.assertEqual(first.returncode, 0, first.stderr)

            # Older installations may already have applied both create_all revisions
            # when the participant photograph model was introduced.
            with closing(sqlite3.connect(database)) as connection:
                connection.execute("DELETE FROM portal_schema_revision WHERE revision='0015_participant_photos'")
                connection.execute('DROP TABLE participant_photo')
                connection.execute("DELETE FROM portal_schema_revision WHERE revision='0017_event_float_outcomes'")
                connection.execute('DROP TABLE event_float_outcome')
                # Rehearse upgrading a deployed customer-display row without
                # losing saved mode, announcement, prices or closing timing.
                connection.execute("DELETE FROM portal_schema_revision WHERE revision='0020_event_display_starting_soon'")
                connection.execute('ALTER TABLE event_display_settings DROP COLUMN starting_soon_minutes')
                connection.execute("DELETE FROM portal_schema_revision WHERE revision='0030_marketing_withdrawal_audit'")
                for field in ('withdrawal_source','withdrawal_channel','withdrawal_actor'):
                    connection.execute(f'ALTER TABLE marketing_preference DROP COLUMN {field}')
                connection.execute("DELETE FROM portal_schema_revision WHERE revision='0029_event_pack_versions'")
                connection.execute('DROP TABLE booking_pack_revision')
                connection.execute("DELETE FROM portal_schema_revision WHERE revision='0027_staff_return_to_work'")
                connection.execute("DROP TABLE staff_return_record")
                connection.execute("DROP TABLE staff_return_policy")
                connection.execute("DELETE FROM portal_schema_revision WHERE revision='0026_event_waiver_mode'")
                connection.execute('ALTER TABLE event_display_settings DROP COLUMN waiver_mode')
                connection.execute("DELETE FROM portal_schema_revision WHERE revision='0021_event_display_advanced_settings'")
                for field in ('show_times','show_countdown','show_prices_outside_session','show_designs_outside_session','layout','status_messages_json'):
                    connection.execute(f'ALTER TABLE event_display_settings DROP COLUMN {field}')
                connection.execute("DELETE FROM portal_schema_revision WHERE revision='0022_pitch_fee_tracker'")
                connection.execute("DELETE FROM portal_schema_revision WHERE revision='0023_pitch_fee_documents'")
                connection.execute("DELETE FROM portal_schema_revision WHERE revision='0024_pitch_fee_deadlines'")
                connection.execute("DELETE FROM portal_schema_revision WHERE revision='0025_pitch_fee_corrections'")
                connection.execute('DROP TABLE pitch_fee_deadline')
                connection.execute('DROP TABLE pitch_fee_correction')
                connection.execute('DROP TABLE pitch_fee_document')
                connection.execute('DROP TABLE pitch_fee_allocation')
                connection.execute('ALTER TABLE cash_movement DROP COLUMN payment_date')
                connection.execute('ALTER TABLE cash_movement DROP COLUMN payment_method')
                connection.execute("INSERT INTO cash_movement (id,token,kind,source,destination,amount,reason,checked_by,recorded_at) VALUES (7001,'legacy-fee','pitch_fee','sumup','other',30,'Old pitch fee','Manager','2026-12-01')")
                connection.execute("INSERT INTO event (id,name,event_date,status,is_current) VALUES (7000,'Migration event','2026-12-31','Closed',0)")
                connection.execute("INSERT INTO event_display_settings (event_id,mode,show_waiver,show_social,show_designs,show_prices,announcement,closing_soon_minutes) VALUES (7000,'normal',1,0,1,0,'Preserve this',30)")
                connection.commit()
                self.assertEqual(connection.execute("SELECT COUNT(*) FROM portal_schema_revision WHERE revision IN ('0001_legacy_schema','0002_operational_records')").fetchone()[0], 2)
            pending_models = command('db-check')
            self.assertNotEqual(pending_models.returncode, 0)
            self.assertIn('0015_participant_photos', pending_models.stderr)
            self.assertIn('0017_event_float_outcomes', pending_models.stderr)
            self.assertIn('0020_event_display_starting_soon', pending_models.stderr)
            self.assertIn('0021_event_display_advanced_settings', pending_models.stderr)
            self.assertIn('0022_pitch_fee_tracker', pending_models.stderr)
            self.assertIn('0023_pitch_fee_documents', pending_models.stderr)
            self.assertIn('0024_pitch_fee_deadlines',pending_models.stderr)
            self.assertIn('0025_pitch_fee_corrections',pending_models.stderr)
            self.assertIn('0026_event_waiver_mode',pending_models.stderr)
            self.assertIn('0027_staff_return_to_work',pending_models.stderr)
            self.assertIn('0029_event_pack_versions',pending_models.stderr)
            self.assertIn('0030_marketing_withdrawal_audit',pending_models.stderr)
            model_upgrade = command('db-upgrade')
            self.assertEqual(model_upgrade.returncode, 0, model_upgrade.stderr)
            self.assertIn('0015_participant_photos', model_upgrade.stdout)
            self.assertIn('0017_event_float_outcomes', model_upgrade.stdout)
            self.assertIn('0020_event_display_starting_soon', model_upgrade.stdout)
            self.assertIn('0021_event_display_advanced_settings', model_upgrade.stdout)
            self.assertIn('0022_pitch_fee_tracker', model_upgrade.stdout)
            self.assertIn('0023_pitch_fee_documents', model_upgrade.stdout)
            self.assertIn('0024_pitch_fee_deadlines',model_upgrade.stdout)
            self.assertIn('0025_pitch_fee_corrections',model_upgrade.stdout)
            self.assertIn('0026_event_waiver_mode',model_upgrade.stdout)
            self.assertIn('0027_staff_return_to_work',model_upgrade.stdout)
            self.assertIn('0029_event_pack_versions',model_upgrade.stdout)
            self.assertIn('0030_marketing_withdrawal_audit',model_upgrade.stdout)
            with closing(sqlite3.connect(database)) as connection:
                self.assertEqual(connection.execute('SELECT COUNT(*) FROM staff_return_policy').fetchone()[0], 0)
                self.assertEqual(connection.execute('SELECT COUNT(*) FROM staff_return_record').fetchone()[0], 0)
                photo_columns = {column[1] for column in connection.execute('PRAGMA table_info(participant_photo)')}
                self.assertTrue({'id','participant_id','client_id','content','created_at','uploaded_by'} <= photo_columns)
                outcome_columns = {column[1] for column in connection.execute('PRAGMA table_info(event_float_outcome)')}
                self.assertTrue({'event_key', 'revision', 'outcome', 'recorded_at'} <= outcome_columns)
                display = connection.execute('SELECT starting_soon_minutes, closing_soon_minutes, announcement, show_social, show_prices FROM event_display_settings WHERE event_id=7000').fetchone()
                self.assertEqual(display, (15,30,'Preserve this',0,0))
                advanced = connection.execute('SELECT show_times,show_countdown,show_prices_outside_session,show_designs_outside_session,layout,status_messages_json FROM event_display_settings WHERE event_id=7000').fetchone()
                self.assertEqual(advanced,(1,1,1,1,'balanced','{}'))
                self.assertEqual(connection.execute('SELECT waiver_mode FROM event_display_settings WHERE event_id=7000').fetchone(),('automatic',))
                self.assertTrue({'id','movement_id','kind','digest','filename','mime','content'} <= {c[1] for c in connection.execute('PRAGMA table_info(pitch_fee_document)')})
                self.assertTrue({'id','movement_id','booking_id','day_number','event_date','amount'} <= {c[1] for c in connection.execute('PRAGMA table_info(pitch_fee_allocation)')})
                self.assertEqual(connection.execute('SELECT amount,payment_date,payment_method FROM cash_movement WHERE id=7001').fetchone(), (30,None,None))
            self.assertEqual(command('db-check').returncode, 0)

            with closing(sqlite3.connect(database)) as connection:
                connection.executescript('''
                    DELETE FROM portal_schema_revision WHERE revision = '0002_operational_records';
                    DELETE FROM portal_schema_revision WHERE revision = '0012_participant_allergy';
                    DELETE FROM portal_schema_revision WHERE revision = '0014_pos_order_cancellation';
                    ALTER TABLE pos_sale DROP COLUMN order_cancelled_at;
                    ALTER TABLE pos_sale DROP COLUMN order_cancelled_by;
                    INSERT INTO pos_sale (reference, created_at, items_json, amount, method, status, merchant, refund_version, price_override)
                    VALUES ('POS-OLD-PENDING', '2026-12-01', '[]', 7.50, 'Card', 'Awaiting verification', 'PREVIEW', 0, 0);
                    ALTER TABLE participant DROP COLUMN allergy_status;
                    ALTER TABLE participant DROP COLUMN allergy_details;
                    ALTER TABLE participant DROP COLUMN allergy_consent_version;
                    DROP INDEX ix_outgoing_email_delivery_key;
                    ALTER TABLE outgoing_email DROP COLUMN delivery_key;
                    INSERT INTO outgoing_email (recipient, sender, subject, body_text, body_html,
                        attachments, kind, trigger, endpoint, status, provider_id, failure, created_at)
                    VALUES ('client@example.com', 'sender@example.com', 'Verify your new CL Paints email',
                        'dummy content', '<p>dummy content</p>', '["dummy"]', 'other', 'historical',
                        '', 'accepted', 'older-provider-record', '', '2026-01-01');
                ''')
                with closing(sqlite3.connect(previous)) as backup:
                    connection.backup(backup)
            upgrade = command('db-upgrade')
            self.assertEqual(upgrade.returncode, 0, upgrade.stderr)
            self.assertIn('Applied 0002_operational_records', upgrade.stdout)
            self.assertIn('0012_participant_allergy', upgrade.stdout)
            self.assertIn('0014_pos_order_cancellation', upgrade.stdout)
            current = command('db-check')
            self.assertEqual(current.returncode, 0, current.stderr)
            release = command('release-check')
            self.assertEqual(release.returncode, 0, release.stderr)
            self.assertIn('/admin/dashboard passed.', release.stdout)
            self.assertIn('/admin/cash-movements passed.', release.stdout)

            with closing(sqlite3.connect(database)) as connection, closing(sqlite3.connect(snapshot)) as copy:
                self.assertIn('event_id', {column[1] for column in connection.execute('PRAGMA table_info(waiver)')})
                self.assertTrue({'allergy_status','allergy_details','allergy_consent_version'} <= {column[1] for column in connection.execute('PRAGMA table_info(participant)')})
                self.assertEqual(connection.execute('SELECT status, amount, order_cancelled_at, order_cancelled_by FROM pos_sale WHERE reference=?', ('POS-OLD-PENDING',)).fetchone(), ('Awaiting verification', 7.5, None, None))
                row = connection.execute('SELECT kind, body_text, body_html, attachments FROM outgoing_email').fetchone()
                self.assertEqual((row[0], row[2], row[3]), ('security', '', '[]'))
                self.assertNotIn('dummy content', row[1])
                connection.backup(copy)
                connection.execute('DELETE FROM outgoing_email')
                connection.commit()

            validate(snapshot)
            saved_copy = restore(snapshot, database)
            validate(saved_copy)
            with closing(sqlite3.connect(database)) as connection:
                self.assertEqual(connection.execute('SELECT COUNT(*) FROM outgoing_email').fetchone()[0], 1)

            restore(previous, database)
            self.assertIn('0002_operational_records', command('db-check').stderr)
            retry = command('db-upgrade')
            self.assertEqual(retry.returncode, 0, retry.stderr)
            with closing(sqlite3.connect(database)) as connection:
                self.assertEqual(connection.execute('SELECT kind FROM outgoing_email').fetchall(), [('security',)])

    def test_legacy_waivers_link_only_to_unambiguous_events(self):
        engine = create_engine('sqlite:///:memory:')
        self.addCleanup(engine.dispose)
        with engine.begin() as connection:
            connection.exec_driver_sql('CREATE TABLE event (id INTEGER PRIMARY KEY, name TEXT, event_date DATE)')
            connection.exec_driver_sql('CREATE TABLE waiver (id INTEGER PRIMARY KEY, event_name TEXT, event_date DATE)')
            connection.exec_driver_sql("INSERT INTO event VALUES (1, 'Unique', '2026-07-12'), (2, 'Duplicate', '2026-07-12'), (3, 'Duplicate', '2026-07-12')")
            connection.exec_driver_sql("INSERT INTO waiver VALUES (1, 'Unique', '2026-07-12'), (2, 'Duplicate', '2026-07-12')")
            link_waiver_events(connection)
            link_waiver_events(connection)
            self.assertEqual(list(connection.exec_driver_sql('SELECT event_id FROM waiver ORDER BY id').scalars()), [1, None])
