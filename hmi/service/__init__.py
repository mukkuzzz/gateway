"""Gateway HMI service package.

The service owns one real Gateway runtime and exposes a small local HTTP/JSON
API.  The Qt HMI is a client of this service; it never talks to protocol
adapters directly.
"""

__version__ = 1
