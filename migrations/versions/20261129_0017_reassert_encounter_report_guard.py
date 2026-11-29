"""Re-assert the encounter_report_guard trigger (DB-29) and end stale participations (SEC-05), ADR-037.

Development/test volumes upgraded to 0010 before the guard was added to that
revision may lack it (see the 0010 downgrade comment). This revision recreates
the function with the 0010 body and the BEFORE UPDATE trigger idempotently.
The service layer also refuses the transition; the trigger is the backstop.

Classification: FORWARD_FIX_ONLY. The downgrade is a no-op so that a downgrade
never removes the guard.
"""
from alembic import op

revision = "20261129_0017"
down_revision = "20261029_0016"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("""
CREATE OR REPLACE FUNCTION protect_encounter_report() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
 IF NEW.status='ENTERED_IN_ERROR' AND EXISTS(SELECT 1 FROM reports WHERE encounter_id=NEW.id AND status IN ('FINAL','AMENDED')) THEN
  RAISE EXCEPTION 'Resolve finalized reports before invalidating encounter' USING ERRCODE='23514';
 END IF;
 RETURN NEW;
END $$;
DROP TRIGGER IF EXISTS encounter_report_guard ON encounters;
CREATE TRIGGER encounter_report_guard BEFORE UPDATE ON encounters FOR EACH ROW EXECUTE FUNCTION protect_encounter_report();
""")
    # SEC-05 data step: participations left ACTIVE on terminal encounters by the pre-fix invalidation are ended.
    op.execute("""
UPDATE encounter_participants p
   SET status='ENDED', ended_at=COALESCE(e.entered_in_error_at, e.completed_at, now()), version=p.version+1
  FROM encounters e
 WHERE e.id=p.encounter_id AND p.status='ACTIVE' AND e.status IN ('ENTERED_IN_ERROR','COMPLETED');
""")


def downgrade():
    # Intentionally a no-op: the guard predates this revision (0010) and must survive downgrades.
    pass
