# Local protocol

The command line, the Python API and the C API talk to the runtime with length-prefixed JSON frames over a channel only your user can open. On Linux and macOS it
is a Unix socket with mode 0600 in a 0700 folder, and the runtime also checks the caller's user id. On Windows it is a named
pipe whose access list holds your user alone and which refuses remote clients. No network port is opened. Each
request is authenticated (MAC over method, parameters, nonce and time) and so is each answer, so another user cannot send
requests and another process cannot pretend to be the runtime. A nonce is accepted once. Large data never travels through
this channel. The schema is `python/av_cli/schemas/driver-ipc-1.0.schema.json`.
