"""C03.1 Reception completeness: check-in rectification (ADR-044) and Reception notifications (F26).

ADR-044 (F10). A check-in registered by mistake is rectified by Reception before the visit starts: the PLANNED encounter
becomes the new terminal status CANCELLED ("ended before it began", never ENTERED_IN_ERROR, which is the Doctor's
clinical invalidation of ADR-037) and the appointment returns to BOOKED. A later check-in creates a new encounter, so
"one encounter per appointment" becomes "one live (non-CANCELLED) encounter per appointment": the unique constraint is
replaced by a partial unique index. A trigger is the database backstop of the service preconditions: only a PLANNED,
never-started encounter without nurse participation and without clinical rows can be cancelled, and CANCELLED is
terminal. The appointment history gains CHECK_IN_RECTIFIED.

F26. Reception receives administrative notifications for Patient portal bookings, cancellations and reschedules and
for visits to close administratively (MB-03): recipient scope RECEPTION and event/notification type
APPOINTMENT_CLOSURE_REQUIRED. The payload allowlist (no clinical content) is unchanged.

Downgrade refuses to run while rows that only this revision can represent exist, instead of rewriting history.
"""
from alembic import op
import sqlalchemy as sa

revision = "20261206_0024"
down_revision = "20261205_0023"
branch_labels = None
depends_on = None

_HISTORY_BEFORE = "event_code IN ('BOOKED','RESCHEDULED','CANCELLED','NO_SHOW','CHECKED_IN','FULFILLED','ADMINISTRATIVELY_CLOSED')"
_HISTORY_AFTER = ("event_code IN ('BOOKED','RESCHEDULED','CANCELLED','NO_SHOW','CHECKED_IN','FULFILLED','ADMINISTRATIVELY_CLOSED',"
                  "'CHECK_IN_RECTIFIED')")
_ENCOUNTER_BEFORE = "status IN ('PLANNED','IN_PROGRESS','COMPLETED','ENTERED_IN_ERROR')"
_ENCOUNTER_AFTER = "status IN ('PLANNED','IN_PROGRESS','COMPLETED','ENTERED_IN_ERROR','CANCELLED')"
_CANCELLATION = ("(status <> 'CANCELLED' AND cancelled_at IS NULL AND cancellation_reason_code IS NULL) OR "
                 "(status = 'CANCELLED' AND cancelled_at IS NOT NULL AND cancellation_reason_code IS NOT NULL AND started_at IS NULL)")
_APPOINTMENT_EVENTS_BEFORE = "'APPOINTMENT_BOOKED','APPOINTMENT_RESCHEDULED','APPOINTMENT_CANCELLED'"
_APPOINTMENT_EVENTS_AFTER = _APPOINTMENT_EVENTS_BEFORE + ",'APPOINTMENT_CLOSURE_REQUIRED'"
_REPORT_EVENTS = "'REPORT_FINALIZED','REPORT_AMENDED'"


def _outbox_checks(appointment_events: str, scopes: str) -> None:
    for name in ("ck_outbox_events_type", "ck_outbox_events_type_matches_aggregate", "ck_outbox_events_recipient_scope"):
        op.drop_constraint(name, "outbox_events", type_="check")
    op.drop_constraint("ck_notifications_type", "notifications", type_="check")
    op.create_check_constraint("ck_outbox_events_type", "outbox_events", f"event_type IN ({appointment_events},{_REPORT_EVENTS})")
    op.create_check_constraint(
        "ck_outbox_events_type_matches_aggregate", "outbox_events",
        f"(aggregate_type='Appointment' AND event_type IN ({appointment_events})) "
        f"OR (aggregate_type='Report' AND event_type IN ({_REPORT_EVENTS}))")
    op.create_check_constraint("ck_outbox_events_recipient_scope", "outbox_events", f"recipient_scope IN ({scopes})")
    op.create_check_constraint("ck_notifications_type", "notifications", f"notification_type IN ({appointment_events},{_REPORT_EVENTS})")


GUARD_FUNCTION = """
CREATE OR REPLACE FUNCTION protect_encounter_cancellation() RETURNS trigger LANGUAGE plpgsql
SET search_path = pg_catalog, pg_temp AS $$
BEGIN
 IF OLD.status = 'CANCELLED' AND (NEW.status <> 'CANCELLED'
     OR NEW.cancelled_at IS DISTINCT FROM OLD.cancelled_at
     OR NEW.cancellation_reason_code IS DISTINCT FROM OLD.cancellation_reason_code) THEN
  RAISE EXCEPTION 'encounter cancellation refused: CANCELLED is terminal' USING ERRCODE = '23514';
 END IF;
 IF NEW.status = 'CANCELLED' AND OLD.status <> 'CANCELLED' THEN
  IF OLD.status <> 'PLANNED' OR OLD.started_at IS NOT NULL OR NEW.started_at IS NOT NULL
     OR EXISTS (SELECT 1 FROM public.encounter_participants WHERE encounter_id = NEW.id AND role_code = 'NURSE')
     OR EXISTS (SELECT 1 FROM public.observations WHERE encounter_id = NEW.id)
     OR EXISTS (SELECT 1 FROM public.allergies WHERE encounter_id = NEW.id)
     OR EXISTS (SELECT 1 FROM public.medication_statements WHERE encounter_id = NEW.id)
     OR EXISTS (SELECT 1 FROM public.problems WHERE encounter_id = NEW.id)
     OR EXISTS (SELECT 1 FROM public.reports WHERE encounter_id = NEW.id)
     OR EXISTS (SELECT 1 FROM public.document_links WHERE encounter_id = NEW.id) THEN
   RAISE EXCEPTION 'encounter cancellation refused: the visit started or has clinical records' USING ERRCODE = '23514';
  END IF;
 END IF;
 RETURN NEW;
END $$;
"""

DOWNGRADE_GUARD = """
DO $$
BEGIN
  IF EXISTS (SELECT 1 FROM encounters WHERE status = 'CANCELLED')
     OR EXISTS (SELECT 1 FROM appointment_history WHERE event_code = 'CHECK_IN_RECTIFIED')
     OR EXISTS (SELECT 1 FROM outbox_events WHERE recipient_scope = 'RECEPTION' OR event_type = 'APPOINTMENT_CLOSURE_REQUIRED')
     OR EXISTS (SELECT 1 FROM notifications WHERE notification_type = 'APPOINTMENT_CLOSURE_REQUIRED') THEN
    RAISE EXCEPTION 'C03.1 rows exist (rectified check-ins or Reception notifications): downgrade would rewrite history';
  END IF;
END $$;
"""


def upgrade():
    # ADR-044: terminal CANCELLED encounter, its own columns (the ENTERED_IN_ERROR columns are never reused)
    op.add_column("encounters", sa.Column("cancelled_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("encounters", sa.Column("cancellation_reason_code", sa.String(64), nullable=True))
    op.drop_constraint("ck_encounters_status", "encounters", type_="check")
    op.create_check_constraint("ck_encounters_status", "encounters", _ENCOUNTER_AFTER)
    op.create_check_constraint("ck_encounters_cancellation", "encounters", _CANCELLATION)
    op.drop_constraint("uq_encounters_appointment", "encounters", type_="unique")
    op.create_index("uq_encounters_appointment_live", "encounters", ["appointment_id"], unique=True,
                    postgresql_where=sa.text("status <> 'CANCELLED'"))
    op.create_index("ix_encounters_appointment", "encounters", ["appointment_id", "status"])
    op.execute(GUARD_FUNCTION)
    op.execute("DROP TRIGGER IF EXISTS encounter_cancellation_guard ON encounters; "
               "CREATE TRIGGER encounter_cancellation_guard BEFORE UPDATE ON encounters "
               "FOR EACH ROW EXECUTE FUNCTION protect_encounter_cancellation();")
    op.drop_constraint("ck_appointment_history_event", "appointment_history", type_="check")
    op.create_check_constraint("ck_appointment_history_event", "appointment_history", _HISTORY_AFTER)
    # F26: Reception administrative notifications
    _outbox_checks(_APPOINTMENT_EVENTS_AFTER, "'PATIENT','PATIENT_AND_STAFF','RECEPTION'")


def downgrade():
    op.execute(DOWNGRADE_GUARD)
    _outbox_checks(_APPOINTMENT_EVENTS_BEFORE, "'PATIENT','PATIENT_AND_STAFF'")
    op.drop_constraint("ck_appointment_history_event", "appointment_history", type_="check")
    op.create_check_constraint("ck_appointment_history_event", "appointment_history", _HISTORY_BEFORE)
    op.execute("DROP TRIGGER IF EXISTS encounter_cancellation_guard ON encounters; "
               "DROP FUNCTION IF EXISTS protect_encounter_cancellation();")
    op.drop_index("ix_encounters_appointment", table_name="encounters")
    op.drop_index("uq_encounters_appointment_live", table_name="encounters")
    op.create_unique_constraint("uq_encounters_appointment", "encounters", ["appointment_id"])
    op.drop_constraint("ck_encounters_cancellation", "encounters", type_="check")
    op.drop_constraint("ck_encounters_status", "encounters", type_="check")
    op.create_check_constraint("ck_encounters_status", "encounters", _ENCOUNTER_BEFORE)
    op.drop_column("encounters", "cancellation_reason_code")
    op.drop_column("encounters", "cancelled_at")
