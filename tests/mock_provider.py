"""Offline provider for integration tests; no network or real identities."""
messages = []
replies = []

def send(config, message, reply_to=""):
    messages.append(message)
    replies.append(reply_to)

def ensure_bridge():
    return True
