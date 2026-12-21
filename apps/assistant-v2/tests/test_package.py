import assistant


def test_package_is_installed():
    """Given a fresh `uv sync`, the package imports: protects against a broken build or src layout."""
    assert assistant.__name__ == "assistant"
