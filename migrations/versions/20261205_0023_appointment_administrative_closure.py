"""Appointment administrative closure history event (C03, MB-03, ADR-043).

An appointment whose started visit was invalidated by the responsible Doctor keeps CHECKED_IN and its occupancy
(ADR-037): the visit happened and the slot is not reopened. Reception closes it administratively with a reason. The
closure is an immutable history event, not a new appointment status, so only the history event_code check changes.

Downgrade refuses to run while closure events exist, instead of deleting history.
"""
from alembic import op

revision = "20261205_0023"
down_revision = "20261202_0022"
branch_labels = None
depends_on = None

_BEFORE = "event_code IN ('BOOKED','RESCHEDULED','CANCELLED','NO_SHOW','CHECKED_IN','FULFILLED')"
_AFTER = "event_code IN ('BOOKED','RESCHEDULED','CANCELLED','NO_SHOW','CHECKED_IN','FULFILLED','ADMINISTRATIVELY_CLOSED')"


def upgrade():
    op.drop_constraint("ck_appointment_history_event", "appointment_history", type_="check")
    op.create_check_constraint("ck_appointment_history_event", "appointment_history", _AFTER)


def downgrade():
    op.execute("""
DO $$
BEGIN
  IF EXISTS (SELECT 1 FROM appointment_history WHERE event_code = 'ADMINISTRATIVELY_CLOSED') THEN
    RAISE EXCEPTION 'administrative closure events exist: downgrade would rewrite appointment history';
  END IF;
END $$;
""")
    op.drop_constraint("ck_appointment_history_event", "appointment_history", type_="check")
    op.create_check_constraint("ck_appointment_history_event", "appointment_history", _BEFORE)
