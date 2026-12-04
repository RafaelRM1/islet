"""The private channel between the agents' hooks and Islet, for the system we are on.

Both versions offer the same names: Listener, connect, peer, hung_up, agent_process, alive.
"""
from . import paths

if paths.WINDOWS:
    from .link_windows import Listener, agent_process, alive, connect, hung_up, peer
else:
    from .link_unix import Listener, agent_process, alive, connect, hung_up, peer

__all__ = ["Listener", "agent_process", "alive", "connect", "hung_up", "peer"]
