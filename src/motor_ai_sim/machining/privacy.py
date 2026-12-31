"""Recursive public projection of a machining result."""

_MONEY = ("cost", "price", "eur", "currency", "rate", "money", "quote")

def public_part(value):
    """Return *value* with monetary keys removed at every nesting level."""
    if isinstance(value, list):
        return [public_part(v) for v in value]
    if isinstance(value, dict):
        return {k: public_part(v) for k, v in value.items()
                if not any(word in str(k).lower() for word in _MONEY)}
    return value
