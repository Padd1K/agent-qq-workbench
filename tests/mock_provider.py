"""Offline provider for integration tests; no network or real identities."""
messages = []

def send(config, message):
    messages.append(message)

def ensure_bridge():
    return True
