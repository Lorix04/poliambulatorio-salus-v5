"""Persist authoritative care-relationship site scope.

Classification: FORWARD_FIX_ONLY with populated care data; empty-schema DDL
round trips only. Legacy manual grants are preserved as UNRESOLVED.
"""
from alembic import op
import sqlalchemy as sa

revision = "20261029_0016"
down_revision = "20260918_0015"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column('care_relationships', sa.Column('location_id', sa.BigInteger(), nullable=True))
    op.add_column('care_relationships', sa.Column('scope_level', sa.String(24), nullable=False, server_default='UNRESOLVED'))
    op.create_foreign_key('fk_care_relationships_org_location', 'care_relationships', 'locations', ['organization_id','location_id'], ['organization_id','id'], ondelete='RESTRICT')
    op.create_check_constraint('ck_care_relationships_site_scope', 'care_relationships', "(scope_level IN ('ORGANIZATION','UNRESOLVED') AND location_id IS NULL) OR (scope_level='LOCATION' AND location_id IS NOT NULL)")
    op.create_index('ix_care_relationships_org_location', 'care_relationships', ['organization_id','location_id','status'])
    # Source resources carry authoritative scope. Never infer historical manual
    # scope from the creator's or clinician's current assignment.
    op.execute("""UPDATE care_relationships c SET location_id=e.location_id, scope_level='LOCATION'
      FROM encounters e WHERE c.encounter_id=e.id AND c.organization_id=e.organization_id""")
    op.execute("""UPDATE care_relationships c SET location_id=a.location_id, scope_level='LOCATION'
      FROM appointments a WHERE c.encounter_id IS NULL AND c.appointment_id=a.id AND c.organization_id=a.organization_id""")


def downgrade():
    if op.get_bind().scalar(sa.text('SELECT EXISTS (SELECT 1 FROM care_relationships)')):
        raise RuntimeError('CARE_SCOPE_FORWARD_FIX_ONLY: populated care scope cannot be discarded')
    op.drop_index('ix_care_relationships_org_location', table_name='care_relationships')
    op.drop_constraint('ck_care_relationships_site_scope', 'care_relationships', type_='check')
    op.drop_constraint('fk_care_relationships_org_location', 'care_relationships', type_='foreignkey')
    op.drop_column('care_relationships', 'scope_level')
    op.drop_column('care_relationships', 'location_id')
