# Local protocol

The command line, the Python API and the C API talk to the runtime over loopback TCP with length-prefixed JSON frames. Each
request is authenticated (MAC over method, parameters, nonce and time) and so is each answer, so another user cannot send
requests and another process cannot pretend to be the runtime. A nonce is accepted once. Large data never travels through
this channel. The schema is `python/av_cli/schemas/driver-ipc-1.0.schema.json`.
