"""Public identifier primitives."""

from uuid import UUID, uuid4


def new_public_id() -> UUID:
    """Generate a non-sequential UUID v4 for external resource identity."""

    return uuid4()
