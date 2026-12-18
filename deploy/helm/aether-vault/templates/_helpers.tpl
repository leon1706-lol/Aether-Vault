{{/*
Chart name and fullname helpers — standard Helm chart-starter pattern.
*/}}
{{- define "aether-vault.name" -}}
{{- .Chart.Name | trunc 63 | trimSuffix "-" }}
{{- end }}

{{- define "aether-vault.fullname" -}}
{{- if .Values.fullnameOverride }}
{{- .Values.fullnameOverride | trunc 63 | trimSuffix "-" }}
{{- else }}
{{- printf "%s" .Release.Name | trunc 63 | trimSuffix "-" }}
{{- end }}
{{- end }}

{{/*
Refuses unsafe combinations at render time, so a bad values file fails `helm template`/`install`
instead of producing a deployment that looks fine and is not.
*/}}
{{- define "aether-vault.validate" -}}
{{- if and (not .Values.auth.requireAuth) (not .Values.auth.allowAnonymous) -}}
{{- fail "auth.requireAuth=false makes the registry anonymous: also set auth.allowAnonymous=true to confirm that is intended" -}}
{{- end -}}
{{- if and .Values.tenancy.enforce (ne .Values.tenancy.casIsolation "isolated") (not .Values.tenancy.allowSharedCas) -}}
{{- fail "tenancy.enforce=true with tenancy.casIsolation=shared lets one tenant read another's objects by hash: use casIsolation=isolated, or set tenancy.allowSharedCas=true to accept that" -}}
{{- end -}}
{{- if and .Values.tenancy.enforce (not .Values.database.appUrl) (not .Values.database.existingSecret) -}}
{{- fail "tenancy.enforce=true needs database.appUrl (a non-superuser role): the owner role bypasses row-level security" -}}
{{- end -}}
{{- $multi := or (gt (int .Values.replicaCount) 1) .Values.autoscaling.enabled -}}
{{- if and $multi (or (ne .Values.rateLimit.backend "redis") (ne .Values.authSpike.backend "redis")) -}}
{{- fail "more than one replica (replicaCount > 1 or autoscaling.enabled) needs rateLimit.backend=redis and authSpike.backend=redis: memory limits are per process" -}}
{{- end -}}
{{- end }}

{{- define "aether-vault.labels" -}}
app.kubernetes.io/name: {{ include "aether-vault.name" . }}
app.kubernetes.io/instance: {{ .Release.Name }}
app.kubernetes.io/version: {{ .Chart.AppVersion | quote }}
app.kubernetes.io/managed-by: {{ .Release.Service }}
helm.sh/chart: {{ printf "%s-%s" .Chart.Name .Chart.Version | replace "+" "_" }}
{{- end }}

{{- define "aether-vault.selectorLabels" -}}
app.kubernetes.io/name: {{ include "aether-vault.name" . }}
app.kubernetes.io/instance: {{ .Release.Name }}
{{- end }}

{{/*
Name of the Secret holding DATABASE_URL/AV_APP_DATABASE_URL/REDIS_URL/AV_API_TOKEN/
AV_AUTH_USERS — either the chart-managed one (templates/secret.yaml) or a caller-supplied
existingSecret, so a real deployment never needs to put credentials in `helm --set` /
values files at all.
*/}}
{{- define "aether-vault.secretName" -}}
{{- if .Values.database.existingSecret }}
{{- .Values.database.existingSecret }}
{{- else }}
{{- printf "%s-secrets" (include "aether-vault.fullname" .) }}
{{- end }}
{{- end }}
