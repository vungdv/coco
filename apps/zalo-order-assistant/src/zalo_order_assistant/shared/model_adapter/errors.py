"""The three kinds of model error, the same for every provider (spec zalo-intake 9.7-9.9)."""


class ModelError(Exception):
    """A model call that gave no usable answer: one of the three kinds below."""


class ModelUnavailable(ModelError):
    """The provider is not reachable, refuses us, is out of quota or is down: every call would fail alike (SYSTEMIC)."""


class ModelTimeout(ModelError):
    """This call timed out or the provider failed on this input (PER_MESSAGE)."""


class ModelInvalid(ModelError):
    """The provider's answer is unusable (PERMANENT)."""
