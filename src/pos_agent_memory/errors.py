"""Exceptions shared by the package."""


class Blocked(RuntimeError):
    """Raised when the memory refuses to continue (fail closed).

    A ``Blocked`` error means the stored state, its signature, a witness or the
    decision journal did not verify. Nothing is repaired automatically.
    """
