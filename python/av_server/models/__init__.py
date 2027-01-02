"""The registry's tables. One declarative `Base`; one file per topic."""
from av_server.tablebase import Base, DEFAULT_TENANT_ID, utcnow_naive, _new_uuid
from av_areas.vault.server.tables import DBCommit, DBObject, DBRef, DBTree
from .activity import DBAuditLog, DBEvent, DBRun, DBRunCommit
from av_areas.agents.server.tables import (DBBlackboardEntry, DBChangeSet, DBCritique, DBImproverVersion,
                                           DBLessons, DBPlan, DBProjectFreeze, DBStrategyEntry, DBTask,
                                           DBToolManifest)
from av_areas.governance.server.tables import DBLegalHold, DBTrashItem
from av_areas.evaluation.server.tables import (DBBudget, DBCanaryResult, DBEvalAdapter, DBEvalResult, DBEvalSuite,
                                               DBPolicyPack, DBReview)
from av_areas.research.server.tables import DBCausalLink
from av_areas.sandbox.server.tables import DBActionLog, DBSandboxJob
from av_areas.accounts.server.tables import (DBAccount, DBAccountIdentity, DBApiToken, DBBillingEvent,
                                             DBDevice, DBDiscount, DBDiscountSlot, DBEmailOutbox,
                                             DBEmailToken, DBGroup, DBGroupMember, DBJobRun, DBLicense,
                                             DBOwnerKey, DBOwnerKeyReset, DBPriceBook, DBPriceChange,
                                             DBPriceConsent, DBReferral, DBRole, DBRoleBinding, DBSession,
                                             DBSpentRefreshToken, DBSsoProvider, DBSubscription,
                                             DBSupportGrant, DBSupportMessage, DBSupportTicket, DBTenant,
                                             DBTenantUsage, DBTrial, DBUsageDaily, DBUser, DBUserIdentity,
                                             DBWorkspaceInvite)
from .identity import DBProject
from .workspace import DBAlertRule, DBComment, DBFabricAuthority, DBFabricMember, DBMention, DBObjectLocation, DBOrgRules, DBPublicPage, DBStorageBackend, DBWorkloadBinding, DBWorkloadIssuer, DBWorkloadProfile, DBWorkloadToken
from av_areas.integrations.server.tables import DBWebhook, DBWebhookDelivery, DBMigrationBatch, DBMigrationCertificate, DBMigrationConnection, DBMigrationEvent, DBMigrationIdentity, DBMigrationJob

#: Readable only with `app.bypass_rls` set (see migrations 0020-0021).
PLATFORM_TABLES = (
    "accounts", "account_identities", "email_tokens", "email_outbox", "spent_refresh_tokens", "devices",
    "trials", "owner_keys", "owner_key_resets", "billing_events", "price_book", "price_changes",
    "price_consents", "job_runs", "discount_slots", "referrals",
)
#: Row-level security by tenant (see migrations 0022-0023).
WORKSPACE_TABLES = (
    "workspace_invites", "subscriptions", "licenses", "support_tickets", "support_messages", "support_grants",
    "tenant_usage", "usage_daily", "discounts", "comments", "mentions", "notification_rules", "storage_backends",
    "object_locations", "trash", "public_pages", "org_rules",
    "workload_issuers", "workload_bindings", "workload_profiles", "workload_tokens",
    "fabric_authorities", "fabric_members",
)

__all__ = ["_new_uuid", "Base", "DBAccount", "DBAccountIdentity", "DBActionLog", "DBAlertRule", "DBApiToken", "DBAuditLog", "DBBillingEvent", "DBBlackboardEntry", "DBBudget", "DBCanaryResult", "DBCausalLink", "DBChangeSet", "DBComment", "DBCommit", "DBCritique", "DBDevice", "DBDiscount", "DBDiscountSlot", "DBEmailOutbox", "DBEmailToken", "DBEvalAdapter", "DBEvalResult", "DBEvalSuite", "DBEvent", "DBFabricAuthority", "DBFabricMember", "DBGroup", "DBGroupMember", "DBImproverVersion", "DBJobRun", "DBLegalHold", "DBLessons", "DBLicense", "DBMention", "DBMigrationBatch", "DBMigrationCertificate", "DBMigrationConnection", "DBMigrationEvent", "DBMigrationIdentity", "DBMigrationJob", "DBObject", "DBObjectLocation", "DBOrgRules", "DBOwnerKey", "DBOwnerKeyReset", "DBPlan", "DBPolicyPack", "DBPriceBook", "DBPriceChange", "DBPriceConsent", "DBProject", "DBProjectFreeze", "DBPublicPage", "DBRef", "DBReferral", "DBReview", "DBRole", "DBRoleBinding", "DBRun", "DBRunCommit", "DBSandboxJob", "DBSession", "DBSpentRefreshToken", "DBSsoProvider", "DBStorageBackend", "DBStrategyEntry", "DBSubscription", "DBSupportGrant", "DBSupportMessage", "DBSupportTicket", "DBTask", "DBTenant", "DBTenantUsage", "DBToolManifest", "DBTrashItem", "DBTree", "DBTrial", "DBUsageDaily", "DBUser", "DBUserIdentity", "DBWebhook", "DBWebhookDelivery", "DBWorkloadBinding", "DBWorkloadIssuer", "DBWorkloadProfile", "DBWorkloadToken", "DBWorkspaceInvite", "DEFAULT_TENANT_ID", "PLATFORM_TABLES", "WORKSPACE_TABLES", "utcnow_naive"]
