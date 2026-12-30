/*
 * avfltr.sys: a file system minifilter that lets an open for reading of a file in an AV Driver mount go to its finished,
 * verified local copy instead. No network, no parsing of remote data.
 *
 * Who is affected. A redirection belongs to the connection that made it and ends with it, so nothing outlives the
 * runtime. It applies only to opens by the same user whose integrity level is not above the runtime's own: nobody can
 * change what another user, or an elevated program of the same user, reads. The opened target is access-checked as usual.
 * A link put where the copy was cannot lead a reader elsewhere: the file that was opened must be the one offered.
 */
#include <fltKernel.h>
#include <ntstrsafe.h>

#include "avfltr.h"

#define AVFLTR_TAG 'tlfA'
#define AVFLTR_BUCKETS 4096
#define AVFLTR_MAX_SID 68

typedef struct _ENTRY {
    LIST_ENTRY Link;
    UNICODE_STRING Source;
    UNICODE_STRING Target;
    UCHAR Identity[AVFLTR_IDENTITY_BYTES];
} ENTRY;

/* travels with a redirected open, across every reparse, to be compared with the file finally opened */
static const GUID g_Redirected = {0x6f1d6a52, 0x3c0e, 0x4b8b, {0x9a, 0x51, 0x2e, 0x0d, 0x7c, 0x44, 0xb1, 0x9e}};

C_ASSERT(sizeof(FILE_ID_INFORMATION) == AVFLTR_IDENTITY_BYTES);

typedef struct _CLIENT {
    LIST_ENTRY Link;
    PFLT_PORT Port;
    UCHAR Sid[AVFLTR_MAX_SID];
    ULONG Integrity;
    ULONG Count;
    LIST_ENTRY Buckets[AVFLTR_BUCKETS];
} CLIENT;

static PFLT_FILTER g_Filter;
static PFLT_PORT g_ServerPort;
static EX_PUSH_LOCK g_Lock; /* the client list and every table */
static LIST_ENTRY g_Clients;
static volatile LONG g_Entries;

DRIVER_INITIALIZE DriverEntry;

static VOID LockShared(VOID)
{
    KeEnterCriticalRegion();
    ExAcquirePushLockShared(&g_Lock);
}

static VOID LockExclusive(VOID)
{
    KeEnterCriticalRegion();
    ExAcquirePushLockExclusive(&g_Lock);
}

static VOID UnlockShared(VOID)
{
    ExReleasePushLockShared(&g_Lock);
    KeLeaveCriticalRegion();
}

static VOID UnlockExclusive(VOID)
{
    ExReleasePushLockExclusive(&g_Lock);
    KeLeaveCriticalRegion();
}

/* The user and the integrity level of a token. */
static NTSTATUS IdentityOf(_In_ PACCESS_TOKEN Token, _Out_writes_bytes_(AVFLTR_MAX_SID) PUCHAR Sid, _Out_ PULONG Integrity)
{
    PTOKEN_USER user = NULL;
    PVOID level = NULL;
    NTSTATUS status;

    *Integrity = 0;
    RtlZeroMemory(Sid, AVFLTR_MAX_SID);
    status = SeQueryInformationToken(Token, TokenUser, (PVOID *)&user);
    if (!NT_SUCCESS(status)) {
        return status;
    }
    status = RtlCopySid(AVFLTR_MAX_SID, (PSID)Sid, user->User.Sid);
    ExFreePool(user);
    if (!NT_SUCCESS(status)) {
        return status;
    }
    /* for this class the kernel returns the level itself in the pointer: not a label, and nothing to free */
    status = SeQueryInformationToken(Token, TokenIntegrityLevel, &level);
    if (NT_SUCCESS(status)) {
        *Integrity = (ULONG)(ULONG_PTR)level;
    }
    return status;
}

static ULONG BucketOf(_In_ PCUNICODE_STRING Name)
{
    ULONG hash = 0;

    if (!NT_SUCCESS(RtlHashUnicodeString(Name, TRUE, HASH_STRING_ALGORITHM_DEFAULT, &hash))) {
        hash = 0;
    }
    return hash % AVFLTR_BUCKETS;
}

static ENTRY *Find(_In_ CLIENT *Client, _In_ PCUNICODE_STRING Source)
{
    PLIST_ENTRY head = &Client->Buckets[BucketOf(Source)], at;

    for (at = head->Flink; at != head; at = at->Flink) {
        ENTRY *entry = CONTAINING_RECORD(at, ENTRY, Link);

        if (RtlEqualUnicodeString(&entry->Source, Source, TRUE)) {
            return entry;
        }
    }
    return NULL;
}

/* Under the exclusive lock. */
static VOID Forget(_Inout_ CLIENT *Client)
{
    ULONG index;

    for (index = 0; index < AVFLTR_BUCKETS; index++) {
        while (!IsListEmpty(&Client->Buckets[index])) {
            ENTRY *entry = CONTAINING_RECORD(RemoveHeadList(&Client->Buckets[index]), ENTRY, Link);

            ExFreePoolWithTag(entry, AVFLTR_TAG);
            InterlockedDecrement(&g_Entries);
        }
    }
    Client->Count = 0;
}

/* Only a path below a device, without "." or ".." parts, is a path. */
static BOOLEAN GoodPath(_In_reads_(Chars) const WCHAR *Path, _In_ USHORT Chars)
{
    static const WCHAR device[] = L"\\Device\\";
    USHORT index, start = 0;

    if (Chars <= RTL_NUMBER_OF(device) - 1 || RtlCompareMemory(Path, device, sizeof(device) - sizeof(WCHAR)) !=
                                                  sizeof(device) - sizeof(WCHAR)) {
        return FALSE;
    }
    for (index = 1; index <= Chars; index++) {
        if (index < Chars && Path[index] == L'\0') {
            return FALSE;
        }
        if (index == Chars || Path[index] == L'\\') {
            USHORT length = (USHORT)(index - start - 1);

            if (length == 0 || (length == 1 && Path[start + 1] == L'.') ||
                (length == 2 && Path[start + 1] == L'.' && Path[start + 2] == L'.')) {
                return FALSE;
            }
            start = index;
        }
    }
    return TRUE;
}

static NTSTATUS Add(_Inout_ CLIENT *Client, _In_ const AVFLTR_MESSAGE *Message)
{
    const WCHAR *source = Message->Paths, *target = Message->Paths + Message->SourceChars;
    SIZE_T bytes = ((SIZE_T)Message->SourceChars + Message->TargetChars) * sizeof(WCHAR);
    ENTRY *entry, *old;

    if (!GoodPath(source, Message->SourceChars) || !GoodPath(target, Message->TargetChars)) {
        return STATUS_OBJECT_PATH_SYNTAX_BAD;
    }
    entry = (ENTRY *)ExAllocatePool2(POOL_FLAG_PAGED, sizeof(ENTRY) + bytes, AVFLTR_TAG);
    if (entry == NULL) {
        return STATUS_INSUFFICIENT_RESOURCES;
    }
    entry->Source.Buffer = (PWCH)(entry + 1);
    entry->Source.Length = entry->Source.MaximumLength = (USHORT)(Message->SourceChars * sizeof(WCHAR));
    entry->Target.Buffer = entry->Source.Buffer + Message->SourceChars;
    entry->Target.Length = entry->Target.MaximumLength = (USHORT)(Message->TargetChars * sizeof(WCHAR));
    RtlCopyMemory(entry->Source.Buffer, source, entry->Source.Length);
    RtlCopyMemory(entry->Target.Buffer, target, entry->Target.Length);
    RtlCopyMemory(entry->Identity, Message->Identity, AVFLTR_IDENTITY_BYTES);

    LockExclusive();
    old = Find(Client, &entry->Source);
    if (old != NULL) {
        RemoveEntryList(&old->Link);
        ExFreePoolWithTag(old, AVFLTR_TAG);
        Client->Count--;
        InterlockedDecrement(&g_Entries);
    }
    if (Client->Count >= AVFLTR_MAX_ENTRIES) {
        UnlockExclusive();
        ExFreePoolWithTag(entry, AVFLTR_TAG);
        return STATUS_QUOTA_EXCEEDED;
    }
    InsertHeadList(&Client->Buckets[BucketOf(&entry->Source)], &entry->Link);
    Client->Count++;
    InterlockedIncrement(&g_Entries);
    UnlockExclusive();
    return STATUS_SUCCESS;
}

static NTSTATUS Message(_In_opt_ PVOID Cookie, _In_reads_bytes_opt_(InputLength) PVOID Input, _In_ ULONG InputLength,
                        _Out_writes_bytes_to_opt_(OutputLength, *Returned) PVOID Output, _In_ ULONG OutputLength,
                        _Out_ PULONG Returned)
{
    CLIENT *client = (CLIENT *)Cookie;
    AVFLTR_MESSAGE *copy;
    NTSTATUS status = STATUS_SUCCESS;

    *Returned = 0;
    if (client == NULL || Input == NULL || InputLength < (ULONG)FIELD_OFFSET(AVFLTR_MESSAGE, Paths) ||
        InputLength > (ULONG)FIELD_OFFSET(AVFLTR_MESSAGE, Paths) + 2 * AVFLTR_PATH_CHARS * sizeof(WCHAR)) {
        return STATUS_INVALID_PARAMETER;
    }
    copy = (AVFLTR_MESSAGE *)ExAllocatePool2(POOL_FLAG_PAGED, InputLength + sizeof(WCHAR), AVFLTR_TAG);
    if (copy == NULL) {
        return STATUS_INSUFFICIENT_RESOURCES;
    }
    /* the buffers are the caller's memory: read once, inside an exception handler */
#pragma warning(push)
#pragma warning(disable : 6320) /* any fault while touching the caller's memory is the caller's error */
    __try {
        ProbeForRead(Input, InputLength, 1);
        RtlCopyMemory(copy, Input, InputLength);
    } __except (EXCEPTION_EXECUTE_HANDLER) {
        status = GetExceptionCode();
    }
#pragma warning(pop)
    if (NT_SUCCESS(status) && copy->Version != AVFLTR_VERSION) {
        status = STATUS_REVISION_MISMATCH;
    }
    if (NT_SUCCESS(status)) {
        switch (copy->Command) {
        case AvfltrVersion:
            if (Output == NULL || OutputLength < sizeof(ULONG)) {
                status = STATUS_BUFFER_TOO_SMALL;
                break;
            }
#pragma warning(push)
#pragma warning(disable : 6320 6001) /* probing an output buffer reads nothing of it */
            __try {
                ProbeForWrite(Output, sizeof(ULONG), sizeof(ULONG));
                *(ULONG *)Output = AVFLTR_VERSION;
                *Returned = sizeof(ULONG);
            } __except (EXCEPTION_EXECUTE_HANDLER) {
                status = GetExceptionCode();
            }
#pragma warning(pop)
            break;
        case AvfltrAdd:
            if (copy->SourceChars > AVFLTR_PATH_CHARS || copy->TargetChars > AVFLTR_PATH_CHARS ||
                InputLength < (ULONG)FIELD_OFFSET(AVFLTR_MESSAGE, Paths) +
                                  ((SIZE_T)copy->SourceChars + copy->TargetChars) * sizeof(WCHAR)) {
                status = STATUS_INVALID_PARAMETER;
                break;
            }
            status = Add(client, copy);
            break;
        case AvfltrClear:
            LockExclusive();
            Forget(client);
            UnlockExclusive();
            break;
        default:
            status = STATUS_INVALID_PARAMETER;
        }
    }
    ExFreePoolWithTag(copy, AVFLTR_TAG);
    return status;
}

static NTSTATUS Connect(_In_ PFLT_PORT Port, _In_opt_ PVOID ServerCookie, _In_reads_bytes_opt_(Size) PVOID Context,
                        _In_ ULONG Size, _Outptr_result_maybenull_ PVOID *Cookie)
{
    SECURITY_SUBJECT_CONTEXT subject;
    CLIENT *client;
    NTSTATUS status;
    ULONG index;

    UNREFERENCED_PARAMETER(ServerCookie);
    UNREFERENCED_PARAMETER(Context);
    UNREFERENCED_PARAMETER(Size);
    *Cookie = NULL;
    client = (CLIENT *)ExAllocatePool2(POOL_FLAG_PAGED, sizeof(CLIENT), AVFLTR_TAG);
    if (client == NULL) {
        return STATUS_INSUFFICIENT_RESOURCES;
    }
    for (index = 0; index < AVFLTR_BUCKETS; index++) {
        InitializeListHead(&client->Buckets[index]);
    }
    SeCaptureSubjectContext(&subject);
    status = IdentityOf(SeQuerySubjectContextToken(&subject), client->Sid, &client->Integrity);
    SeReleaseSubjectContext(&subject);
    if (!NT_SUCCESS(status)) {
        ExFreePoolWithTag(client, AVFLTR_TAG);
        return status;
    }
    client->Port = Port;
    LockExclusive();
    InsertTailList(&g_Clients, &client->Link);
    UnlockExclusive();
    *Cookie = client;
    return STATUS_SUCCESS;
}

static VOID Disconnect(_In_opt_ PVOID Cookie)
{
    CLIENT *client = (CLIENT *)Cookie;

    if (client == NULL) {
        return;
    }
    LockExclusive();
    RemoveEntryList(&client->Link);
    Forget(client);
    UnlockExclusive();
    FltCloseClientPort(g_Filter, &client->Port);
    ExFreePoolWithTag(client, AVFLTR_TAG);
}

/* Anything that could change the file, its name or its security keeps going to the mount, which refuses it. */
#define AVFLTR_WRITES (FILE_WRITE_DATA | FILE_APPEND_DATA | FILE_WRITE_EA | FILE_WRITE_ATTRIBUTES | DELETE | WRITE_DAC | \
                       WRITE_OWNER | GENERIC_WRITE | GENERIC_ALL | MAXIMUM_ALLOWED)

/* The identity a redirected open carries, or NULL for every other open. */
static PVOID Expected(_In_ PFLT_CALLBACK_DATA Data)
{
    PECP_LIST list = NULL;
    PVOID context = NULL;

    if (!NT_SUCCESS(FltGetEcpListFromCallbackData(g_Filter, Data, &list)) || list == NULL ||
        !NT_SUCCESS(FltFindExtraCreateParameter(g_Filter, list, &g_Redirected, &context, NULL)) ||
        FltIsEcpFromUserMode(g_Filter, context)) {
        return NULL;
    }
    return context;
}

static NTSTATUS Expect(_Inout_ PFLT_CALLBACK_DATA Data, _In_reads_bytes_(AVFLTR_IDENTITY_BYTES) const UCHAR *Identity)
{
    PECP_LIST list = NULL;
    PVOID context = NULL;
    NTSTATUS status = FltGetEcpListFromCallbackData(g_Filter, Data, &list);

    if (!NT_SUCCESS(status)) {
        return status;
    }
    if (list == NULL) {
        status = FltAllocateExtraCreateParameterList(g_Filter, 0, &list);
        if (!NT_SUCCESS(status)) {
            return status;
        }
        status = FltSetEcpListIntoCallbackData(g_Filter, Data, list); /* the system frees it with the open */
        if (!NT_SUCCESS(status)) {
            FltFreeExtraCreateParameterList(g_Filter, list);
            return status;
        }
    }
    status = FltAllocateExtraCreateParameter(g_Filter, &g_Redirected, AVFLTR_IDENTITY_BYTES, 0, NULL, AVFLTR_TAG,
                                             &context);
    if (!NT_SUCCESS(status)) {
        return status;
    }
    RtlCopyMemory(context, Identity, AVFLTR_IDENTITY_BYTES);
    status = FltInsertExtraCreateParameter(g_Filter, list, context);
    if (!NT_SUCCESS(status)) {
        FltFreeExtraCreateParameter(g_Filter, context);
    }
    return status;
}

static FLT_POSTOP_CALLBACK_STATUS PostCreate(_Inout_ PFLT_CALLBACK_DATA Data, _In_ PCFLT_RELATED_OBJECTS Objects,
                                             _In_opt_ PVOID CompletionContext, _In_ FLT_POST_OPERATION_FLAGS Flags)
{
    FILE_ID_INFORMATION actual;

    /* a reparse is not the end: the next pass is checked */
    if (CompletionContext == NULL || FlagOn(Flags, FLTFL_POST_OPERATION_DRAINING) ||
        !NT_SUCCESS(Data->IoStatus.Status) || Data->IoStatus.Status == STATUS_REPARSE) {
        return FLT_POSTOP_FINISHED_PROCESSING;
    }
    if (!NT_SUCCESS(FltQueryInformationFile(Objects->Instance, Objects->FileObject, &actual, sizeof(actual),
                                            FileIdInformation, NULL)) ||
        RtlCompareMemory(&actual, CompletionContext, AVFLTR_IDENTITY_BYTES) != AVFLTR_IDENTITY_BYTES) {
        FltCancelFileOpen(Objects->Instance, Objects->FileObject);
        Data->IoStatus.Status = STATUS_ACCESS_DENIED;
        Data->IoStatus.Information = 0;
    }
    return FLT_POSTOP_FINISHED_PROCESSING;
}

static FLT_PREOP_CALLBACK_STATUS PreCreate(_Inout_ PFLT_CALLBACK_DATA Data, _In_ PCFLT_RELATED_OBJECTS Objects,
                                           _Flt_CompletionContext_Outptr_ PVOID *CompletionContext)
{
    PFLT_IO_PARAMETER_BLOCK io = Data->Iopb;
    PFLT_FILE_NAME_INFORMATION name = NULL;
    UCHAR sid[AVFLTR_MAX_SID];
    ULONG integrity, disposition, options;
    PACCESS_TOKEN token;
    PLIST_ENTRY at;
    UNICODE_STRING target = {0};
    UCHAR identity[AVFLTR_IDENTITY_BYTES];
    PVOID expected;
    FLT_PREOP_CALLBACK_STATUS answer = FLT_PREOP_SUCCESS_NO_CALLBACK;

    *CompletionContext = NULL;
    expected = Expected(Data);
    if (expected != NULL) { /* the redirected open itself, checked when it is done */
        *CompletionContext = expected;
        return FLT_PREOP_SUCCESS_WITH_CALLBACK;
    }
    if (ReadNoFence(&g_Entries) == 0 || Data->RequestorMode == KernelMode || io->Parameters.Create.SecurityContext == NULL) {
        return answer;
    }
    options = io->Parameters.Create.Options & 0x00ffffff;
    disposition = io->Parameters.Create.Options >> 24;
    if (disposition != FILE_OPEN || (options & (FILE_DIRECTORY_FILE | FILE_OPEN_BY_FILE_ID | FILE_DELETE_ON_CLOSE)) ||
        (io->OperationFlags & (SL_OPEN_PAGING_FILE | SL_OPEN_TARGET_DIRECTORY)) ||
        (io->Parameters.Create.SecurityContext->DesiredAccess & AVFLTR_WRITES)) {
        return answer;
    }
    if (!NT_SUCCESS(FltGetFileNameInformation(Data, FLT_FILE_NAME_OPENED | FLT_FILE_NAME_QUERY_DEFAULT, &name))) {
        return answer;
    }
    token = SeQuerySubjectContextToken(&io->Parameters.Create.SecurityContext->AccessState->SubjectSecurityContext);
    if (!NT_SUCCESS(IdentityOf(token, sid, &integrity))) {
        FltReleaseFileNameInformation(name);
        return answer;
    }

    LockShared();
    for (at = g_Clients.Flink; at != &g_Clients; at = at->Flink) {
        CLIENT *client = CONTAINING_RECORD(at, CLIENT, Link);
        ENTRY *entry;

        if (integrity > client->Integrity || !RtlEqualSid((PSID)sid, (PSID)client->Sid)) {
            continue;
        }
        entry = Find(client, &name->Name);
        if (entry == NULL) {
            continue;
        }
        target.Buffer = (PWCH)ExAllocatePool2(POOL_FLAG_PAGED, entry->Target.Length, AVFLTR_TAG);
        if (target.Buffer != NULL) {
            RtlCopyMemory(target.Buffer, entry->Target.Buffer, entry->Target.Length);
            target.Length = target.MaximumLength = entry->Target.Length;
            RtlCopyMemory(identity, entry->Identity, AVFLTR_IDENTITY_BYTES);
        }
        break;
    }
    UnlockShared();
    FltReleaseFileNameInformation(name);

    if (target.Buffer != NULL) {
        /* a redirect that cannot be checked is not made: the mount serves the file */
        if (NT_SUCCESS(Expect(Data, identity)) && NT_SUCCESS(IoReplaceFileObjectName(Objects->FileObject, target.Buffer, target.Length))) {
            Data->IoStatus.Status = STATUS_REPARSE;
            Data->IoStatus.Information = IO_REPARSE;
            answer = FLT_PREOP_COMPLETE;
        }
        ExFreePoolWithTag(target.Buffer, AVFLTR_TAG);
    }
    return answer;
}

static NTSTATUS InstanceSetup(_In_ PCFLT_RELATED_OBJECTS Objects, _In_ FLT_INSTANCE_SETUP_FLAGS Flags,
                              _In_ DEVICE_TYPE Device, _In_ FLT_FILESYSTEM_TYPE FileSystem)
{
    UNREFERENCED_PARAMETER(Objects);
    UNREFERENCED_PARAMETER(Flags);
    UNREFERENCED_PARAMETER(FileSystem);
    UNREFERENCED_PARAMETER(Device); /* network volumes too: a link there is checked like any other */
    return STATUS_SUCCESS;
}

static NTSTATUS Unload(_In_ FLT_FILTER_UNLOAD_FLAGS Flags)
{
    UNREFERENCED_PARAMETER(Flags);
    FltCloseCommunicationPort(g_ServerPort);
    FltUnregisterFilter(g_Filter); /* disconnects every client, which frees its table */
    return STATUS_SUCCESS;
}

static const FLT_OPERATION_REGISTRATION Operations[] = {
    {IRP_MJ_CREATE, 0, PreCreate, PostCreate},
    {IRP_MJ_OPERATION_END},
};

static const FLT_REGISTRATION Registration = {
    sizeof(FLT_REGISTRATION),
    FLT_REGISTRATION_VERSION,
    0,
    NULL,
    Operations,
    Unload,
    InstanceSetup,
};

NTSTATUS DriverEntry(_In_ PDRIVER_OBJECT Driver, _In_ PUNICODE_STRING RegistryPath)
{
    PSECURITY_DESCRIPTOR descriptor = NULL;
    UNICODE_STRING port = RTL_CONSTANT_STRING(AVFLTR_PORT_NAME);
    OBJECT_ATTRIBUTES attributes;
    PACL acl = NULL;
    BOOLEAN present, defaulted;
    NTSTATUS status;
    ULONG size;

    UNREFERENCED_PARAMETER(RegistryPath);
    ExInitializeDriverRuntime(DrvRtPoolNxOptIn);
    ExInitializePushLock(&g_Lock);
    InitializeListHead(&g_Clients);
    status = FltRegisterFilter(Driver, &Registration, &g_Filter);
    if (!NT_SUCCESS(status)) {
        return status;
    }
    status = FltBuildDefaultSecurityDescriptor(&descriptor, FLT_PORT_ALL_ACCESS);
    if (NT_SUCCESS(status)) {
        /* every signed-in user may connect: a redirection only ever affects that user's own opens */
        status = RtlGetDaclSecurityDescriptor(descriptor, &present, &acl, &defaulted);
        if (NT_SUCCESS(status) && (!present || acl == NULL)) {
            status = STATUS_INVALID_ACL;
        }
        if (NT_SUCCESS(status) && acl != NULL) {
            size = acl->AclSize + sizeof(ACCESS_ALLOWED_ACE) + RtlLengthSid(SeExports->SeAuthenticatedUsersSid);
            PACL wider = (PACL)ExAllocatePool2(POOL_FLAG_PAGED, size, AVFLTR_TAG);

            status = STATUS_INSUFFICIENT_RESOURCES;
            if (wider != NULL) {
                PVOID ace;
                ULONG index;

                status = RtlCreateAcl(wider, size, ACL_REVISION);
                for (index = 0; NT_SUCCESS(status) && index < acl->AceCount; index++) {
                    status = RtlGetAce(acl, index, &ace);
                    if (NT_SUCCESS(status)) {
                        status = RtlAddAce(wider, ACL_REVISION, MAXULONG, ace, ((PACE_HEADER)ace)->AceSize);
                    }
                }
                if (NT_SUCCESS(status)) {
                    status = RtlAddAccessAllowedAce(wider, ACL_REVISION, FLT_PORT_CONNECT | FLT_PORT_ALL_ACCESS,
                                                    SeExports->SeAuthenticatedUsersSid);
                }
                if (NT_SUCCESS(status)) {
                    status = RtlSetDaclSecurityDescriptor(descriptor, TRUE, wider, FALSE);
                }
                if (NT_SUCCESS(status)) {
                    InitializeObjectAttributes(&attributes, &port, OBJ_KERNEL_HANDLE | OBJ_CASE_INSENSITIVE, NULL,
                                               descriptor);
                    status = FltCreateCommunicationPort(g_Filter, &g_ServerPort, &attributes, NULL, Connect, Disconnect,
                                                        Message, 64);
                }
                ExFreePoolWithTag(wider, AVFLTR_TAG);
            }
        }
        FltFreeSecurityDescriptor(descriptor);
    }
    if (NT_SUCCESS(status)) {
        status = FltStartFiltering(g_Filter);
        if (!NT_SUCCESS(status)) {
            FltCloseCommunicationPort(g_ServerPort);
        }
    }
    if (!NT_SUCCESS(status)) {
        FltUnregisterFilter(g_Filter);
    }
    return status;
}
