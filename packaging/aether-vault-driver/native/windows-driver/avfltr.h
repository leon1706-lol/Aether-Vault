/* The messages between the AV Driver runtime and avfltr.sys, over the filter communication port. */
#pragma once

#define AVFLTR_PORT_NAME L"\\AvfltrPort"
#define AVFLTR_VERSION 2u
#define AVFLTR_IDENTITY_BYTES 24u /* FILE_ID_INFORMATION: volume serial and 128-bit file id */
#define AVFLTR_PATH_CHARS 32767u
#define AVFLTR_MAX_ENTRIES 100000u

typedef enum _AVFLTR_COMMAND {
    AvfltrVersion = 1, /* answers with AVFLTR_VERSION */
    AvfltrAdd = 2,     /* from now on, reading `source` opens `target`, if it still is the file `Identity` names */
    AvfltrClear = 3,   /* forget everything this connection has added */
} AVFLTR_COMMAND;

/* `Paths` holds the source and then the target, both NT paths (\Device\...), without terminators. */
typedef struct _AVFLTR_MESSAGE {
    unsigned long Version;
    unsigned long Command;
    unsigned short SourceChars;
    unsigned short TargetChars;
    unsigned char Identity[AVFLTR_IDENTITY_BYTES];
    wchar_t Paths[1];
} AVFLTR_MESSAGE;
