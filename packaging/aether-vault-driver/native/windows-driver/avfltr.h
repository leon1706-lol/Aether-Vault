/* The messages between the AV Driver runtime and avfltr.sys, over the filter communication port. */
#pragma once

#define AVFLTR_PORT_NAME L"\\AvfltrPort"
#define AVFLTR_VERSION 1u
#define AVFLTR_PATH_CHARS 32767u
#define AVFLTR_MAX_ENTRIES 100000u

typedef enum _AVFLTR_COMMAND {
    AvfltrVersion = 1, /* answers with AVFLTR_VERSION */
    AvfltrAdd = 2,     /* from now on, reading `source` opens `target` */
    AvfltrClear = 3,   /* forget everything this connection has added */
} AVFLTR_COMMAND;

/* `Paths` holds the source and then the target, both NT paths (\Device\...), without terminators. */
typedef struct _AVFLTR_MESSAGE {
    unsigned long Version;
    unsigned long Command;
    unsigned short SourceChars;
    unsigned short TargetChars;
    wchar_t Paths[1];
} AVFLTR_MESSAGE;
