"""The engine: the vault on this computer (repository, index, refs, storage, sync, offline queue) and the registry client.
Layer 2: it imports only `av_core`, never a command, the SDK or the server (`tests/test_structure.py`)."""
