"""The queries of the outbox: OutboxScreenRepository reads through the
request's session, OutboxRepository through a connection of its own, which
whoever opens it commits (see outbox.py)."""

from sqlalchemy import and_, delete, func, insert, or_, select, update

from splent_framework.repositories.BaseRepository import BaseRepository
from splent_io.splent_feature_mail.models import (
    FAILED,
    HELD,
    QUEUED,
    SENDING,
    SENT,
    MailOutbox,
)

_TABLE = MailOutbox.__table__
#: When a mail was last tried, or written if it never was.
_LAST_MOVED = func.coalesce(_TABLE.c.last_attempt_at, _TABLE.c.created_at)


class OutboxScreenRepository(BaseRepository):
    def __init__(self):
        super().__init__(MailOutbox)

    def failed(self, limit: int) -> list[MailOutbox]:
        return self._newest(MailOutbox.query.filter_by(state=FAILED), limit)

    def waiting_to_retry(self, limit: int) -> list[MailOutbox]:
        """Tried already, and waiting for another attempt or in one."""
        return self._newest(
            MailOutbox.query.filter(
                MailOutbox.state.in_((QUEUED, SENDING)), MailOutbox.attempts > 0
            ),
            limit,
        )

    @staticmethod
    def _newest(query, limit: int) -> list[MailOutbox]:
        return (
            query.order_by(MailOutbox.created_at.desc(), MailOutbox.id.desc())
            .limit(limit)
            .all()
        )


class OutboxRepository:
    def __init__(self, connection):
        self.connection = connection

    def add(self, **values) -> int:
        result = self.connection.execute(insert(_TABLE).values(**values))
        return int(result.inserted_primary_key[0])

    def find(self, mail_id: int):
        return self.connection.execute(
            select(_TABLE).where(_TABLE.c.id == mail_id)
        ).one_or_none()

    def claim(self, mail_id: int, now):
        """The row, taken from queued to sending with the attempt counted, in
        one UPDATE that only one attempt can win. None when it was not
        queued."""
        won = self.connection.execute(
            update(_TABLE)
            .where(_TABLE.c.id == mail_id, _TABLE.c.state == QUEUED)
            .values(
                state=SENDING,
                attempts=_TABLE.c.attempts + 1,
                last_attempt_at=now,
            )
        ).rowcount
        if not won:
            return None
        return self.connection.execute(
            select(_TABLE).where(_TABLE.c.id == mail_id)
        ).one()

    def change(self, mail_id: int, **values) -> None:
        self.connection.execute(
            update(_TABLE).where(_TABLE.c.id == mail_id).values(**values)
        )

    def take_back_stuck(self, before) -> None:
        """Queue again the mails whose attempt began before ``before``."""
        self.connection.execute(
            update(_TABLE)
            .where(_TABLE.c.state == SENDING, _TABLE.c.last_attempt_at < before)
            .values(state=QUEUED)
        )

    def idle_ids(self, before) -> list[int]:
        """The queued mails that nothing has tried since ``before``."""
        rows = self.connection.execute(
            select(_TABLE.c.id)
            .where(_TABLE.c.state == QUEUED, _LAST_MOVED < before)
            .order_by(_TABLE.c.created_at, _TABLE.c.id)
        ).all()
        return [row.id for row in rows]

    def count_held_by_tag(self) -> dict[str, int]:
        rows = self.connection.execute(
            select(_TABLE.c.hold_tag, func.count())
            .where(_TABLE.c.state == HELD)
            .group_by(_TABLE.c.hold_tag)
            .order_by(_TABLE.c.hold_tag)
        ).all()
        return {tag: number for tag, number in rows}

    def lock_held_ids(self, tag: str) -> list[int]:
        """The mails held under ``tag``, oldest first, locked."""
        rows = self.connection.execute(
            select(_TABLE.c.id)
            .where(_TABLE.c.state == HELD, _TABLE.c.hold_tag == tag)
            .order_by(_TABLE.c.created_at, _TABLE.c.id)
            .with_for_update()
        ).all()
        return [row.id for row in rows]

    def queue_held(self, ids: list[int]) -> None:
        self.connection.execute(
            update(_TABLE)
            .where(_TABLE.c.id.in_(ids), _TABLE.c.state == HELD)
            .values(state=QUEUED, attempts=0)
        )

    def queue_failed(self, mail_id: int) -> bool:
        """Whether it was a failed mail that can be sent again, now queued."""
        return bool(
            self.connection.execute(
                update(_TABLE)
                .where(
                    _TABLE.c.id == mail_id,
                    _TABLE.c.state == FAILED,
                    _TABLE.c.retryable.is_(True),
                )
                .values(state=QUEUED, attempts=0)
            ).rowcount
        )

    def retryable_failed_ids(self) -> list[int]:
        rows = self.connection.execute(
            select(_TABLE.c.id).where(
                _TABLE.c.state == FAILED, _TABLE.c.retryable.is_(True)
            )
        ).all()
        return [row.id for row in rows]

    def delete_settled(self, mail_id: int) -> bool:
        """Whether it was a mail failed or sent, now deleted."""
        return bool(
            self.connection.execute(
                delete(_TABLE).where(
                    _TABLE.c.id == mail_id, _TABLE.c.state.in_((FAILED, SENT))
                )
            ).rowcount
        )

    def delete_settled_before(self, before) -> int:
        """Delete the mails sent or failed before ``before``. How many."""
        sent_long_ago = and_(_TABLE.c.state == SENT, _TABLE.c.sent_at < before)
        failed_long_ago = and_(_TABLE.c.state == FAILED, _LAST_MOVED < before)
        return self.connection.execute(
            delete(_TABLE).where(or_(sent_long_ago, failed_long_ago))
        ).rowcount

    def count_by_state(self) -> dict[str, int]:
        rows = self.connection.execute(
            select(_TABLE.c.state, func.count()).group_by(_TABLE.c.state)
        ).all()
        return {state: number for state, number in rows}
