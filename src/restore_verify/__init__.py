"""Prove backups are restorable.

A backup you have never restored is a hypothesis. This tool turns it into a
measurement: it restores into an ephemeral target, runs health checks against
the restored data, records how long it took, and keeps the history.
"""

__version__ = "0.1.0"
