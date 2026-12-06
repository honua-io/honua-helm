{{- define "honua.transcriptSigningConfig" -}}
{{- $cfg := dig "transcriptSigning" dict (.Values.security | default dict) -}}
{{- $keyId := trim (toString (default "" (get $cfg "keyId"))) -}}
{{- $keyArn := trim (toString (default "" (get $cfg "keyArn"))) -}}
{{- dict "keyId" $keyId "keyArn" $keyArn "enabled" (or (ne $keyId "") (ne $keyArn "")) | toJson -}}
{{- end -}}

{{- define "honua.transcriptSigningEnv" -}}
{{- $cfg := include "honua.transcriptSigningConfig" . | fromJson -}}
{{- $env := dict -}}
{{- if $cfg.enabled -}}
{{- $_ := set $env "StudioAiProxy__TranscriptSigning__KeyId" $cfg.keyId -}}
{{- $_ := set $env "StudioAiProxy__TranscriptSigning__KeyArn" $cfg.keyArn -}}
{{- end -}}
{{- toJson $env -}}
{{- end -}}

{{- define "honua.validateTranscriptSigningEnvName" -}}
{{- $name := lower (replace ":" "__" .name) -}}
{{- if or (eq $name "honua_transcript_signing_key") (hasPrefix "studioaiproxy__transcriptsigning__privatekey" $name) -}}
{{- fail (printf "Remove %s from environment overrides. Private transcript signing material and private key references are unsupported; configure an AWS KMS ML-DSA-65 key through security.transcriptSigning." .name) -}}
{{- end -}}
{{- if and .enabled (has $name (list "studioaiproxy__transcriptsigning__keyid" "studioaiproxy__transcriptsigning__keyarn")) -}}
{{- fail (printf "%s must be configured through security.transcriptSigning values, not duplicated in environment overrides." .name) -}}
{{- end -}}
{{- end -}}

{{- define "honua.validateTranscriptSigning" -}}
{{- $cfg := include "honua.transcriptSigningConfig" . | fromJson -}}
{{- if $cfg.enabled -}}
{{- $arn := "^arn:aws[a-z-]*:kms:[a-z0-9-]+:[0-9]{12}:key/([0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}|mrk-[0-9a-fA-F]{32})$" -}}
{{- if not (regexMatch "^[A-Za-z0-9._-]{1,128}$" $cfg.keyId) -}}
{{- fail "security.transcriptSigning.keyId must be 1-128 letters, digits, dots, underscores, or hyphens when transcript signing is configured." -}}
{{- end -}}
{{- if not (regexMatch $arn $cfg.keyArn) -}}
{{- fail "security.transcriptSigning.keyArn must be an immutable AWS KMS key ARN (never an alias) when transcript signing is configured." -}}
{{- end -}}
{{- if or (not .Values.serviceAccount.name) (eq .Values.serviceAccount.name "default") -}}
{{- fail "security.transcriptSigning requires a named server serviceAccount bound to the AWS KMS signing role." -}}
{{- end -}}
{{- if eq (include "honua.migrationsJob.enabled" .) "true" -}}
{{- $migrationSa := trim (toString (dig "job" "serviceAccountName" "" (.Values.migrations | default dict))) -}}
{{- $resolvedMigrationSa := include "honua.migrationsJob.serviceAccountName" . -}}
{{- if or (not $migrationSa) (eq $resolvedMigrationSa "default") (eq $resolvedMigrationSa (include "honua.serviceAccountName" .)) -}}
{{- fail "security.transcriptSigning with migrations.job.enabled requires a dedicated migrations.job.serviceAccountName distinct from serviceAccount.name so the migration Job does not inherit KMS transcript signing permissions." -}}
{{- end -}}
{{- end -}}
{{- end -}}
{{- $gp := include "honua.gpJobs.values" . | fromJson -}}
{{- range $source := list .Values.config.env .Values.secret.env -}}
{{- range $name, $value := $source -}}
{{- if $value -}}
{{- include "honua.validateTranscriptSigningEnvName" (dict "name" $name "enabled" $cfg.enabled) -}}
{{- end -}}
{{- end -}}
{{- end -}}
{{- range $name, $_ := (get $gp "workerEnv" | default dict) -}}
{{- include "honua.validateTranscriptSigningEnvName" (dict "name" $name "enabled" $cfg.enabled) -}}
{{- end -}}
{{- range .Values.extraEnv -}}
{{- include "honua.validateTranscriptSigningEnvName" (dict "name" (.name | default "") "enabled" $cfg.enabled) -}}
{{- end -}}
{{- range (include "honua.gpJobs.workerSecretKeys" . | fromJsonArray) -}}
{{- include "honua.validateTranscriptSigningEnvName" (dict "name" . "enabled" $cfg.enabled) -}}
{{- end -}}
{{- end -}}
