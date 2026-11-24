"""Authenticated in-app notification inbox."""

from __future__ import annotations

from sqlalchemy import func, or_, select, update

from app.v2.identity.errors import ForbiddenError, PreconditionFailedError, ResourceNotFoundError
from app.v2.notifications.models import Notification


class NotificationService:
    def __init__(self, clock):
        self.clock = clock

    def list(self, db, principal, *, state=None, q=None, sort="desc", page=1, page_size=25):
        if not principal.has("notification.read"):
            raise ForbiddenError()
        with db.begin():
            query = select(Notification).where(Notification.recipient_user_id == principal.user_id)
            if state is not None:
                query = query.where(Notification.state == state)
            if q and (needle := q.strip()):
                query = query.where(or_(
                    Notification.title.icontains(needle, autoescape=True),
                    Notification.message.icontains(needle, autoescape=True),
                ))
            order = Notification.created_at.asc() if sort == "asc" else Notification.created_at.desc()
            total = db.scalar(select(func.count()).select_from(query.subquery())) or 0
            rows = list(
                db.scalars(
                    query.order_by(order, Notification.public_id)
                    .offset((page - 1) * page_size)
                    .limit(page_size)
                )
            )
        return [self.output(row) for row in rows], total

    def mark_all_read(self, db, principal):
        if not principal.has("notification.read"):
            raise ForbiddenError()
        # One statement, recipient-scoped and atomic. Rows delivered after its snapshot
        # remain unread. A retry never changes the version of an already read row.
        with db.begin():
            result = db.execute(
                update(Notification).where(
                    Notification.recipient_user_id == principal.user_id,
                    Notification.state == "UNREAD",
                ).values(state="READ", read_at=self.clock.now(), version=Notification.version + 1)
            )
            return result.rowcount

    def mark_read(self, db, principal, *, public_id, expected_version):
        if not principal.has("notification.read"):
            raise ForbiddenError()
        with db.begin():
            row = db.scalar(
                select(Notification)
                .where(
                    Notification.public_id == public_id,
                    Notification.recipient_user_id == principal.user_id,
                )
                .with_for_update()
            )
            if row is None:
                raise ResourceNotFoundError()
            if row.state == "READ":
                return row
            if row.version != expected_version:
                raise PreconditionFailedError()
            row.state = "READ"
            row.read_at = self.clock.now()
            row.version += 1
        return row

    @staticmethod
    def output(row):
        return {
            "public_id": str(row.public_id),
            "type": row.notification_type,
            "title": row.title,
            "message": row.message,
            "resource_type": row.resource_type,
            "resource_public_id": str(row.resource_public_id),
            "state": row.state,
            "version": row.version,
            "created_at": row.created_at.isoformat(),
            "read_at": row.read_at.isoformat() if row.read_at else None,
        }
