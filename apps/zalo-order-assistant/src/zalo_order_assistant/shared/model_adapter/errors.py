"""The three failure kinds of a model call, the same for every provider (spec zalo-intake 9.7-9.9)."""


class ModelUnavailable(Exception):
    """The provider is not reachable, refuses us, is out of quota or is down: every call would fail alike (SYSTEMIC)."""


class ModelTimeout(Exception):
    """This call timed out or the provider failed on this input (PER_MESSAGE)."""


class ModelInvalid(Exception):
    """The provider's answer is unusable (PERMANENT)."""
