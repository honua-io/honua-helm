{{- define "honua.managedKeysProvider" -}}
{{- dig "managedKeys" "provider" "" .Values.security -}}
{{- end -}}

{{- define "honua.managedKeysEnv" -}}
{{- $provider := include "honua.managedKeysProvider" . -}}
{{- $env := dict -}}
{{- if $provider -}}
{{- $_ := set $env "Operations__SecretChannel__KeyRingProvider" $provider -}}
{{- $keys := .Values.security.managedKeys -}}
{{- if eq $provider "AwsKms" -}}
{{- $_ := set $env "Operations__SecretChannel__AwsKmsKeyArn" $keys.aws.keyRingKeyArn -}}
{{- $_ := set $env "Operations__SecretChannel__AwsKmsConnectionKeyArn" $keys.aws.connectionKeyArn -}}
{{- else -}}
{{- $_ := set $env "Operations__SecretChannel__VaultAddress" $keys.vault.address -}}
{{- $_ := set $env "Operations__SecretChannel__VaultTransitMount" $keys.vault.transitMount -}}
{{- $_ := set $env "Operations__SecretChannel__VaultTransitKey" $keys.vault.keyRingKey -}}
{{- $_ := set $env "Operations__SecretChannel__VaultTransitConnectionKey" $keys.vault.connectionKey -}}
{{- $_ := set $env "Operations__SecretChannel__VaultAuthMount" $keys.vault.authMount -}}
{{- $_ := set $env "Operations__SecretChannel__VaultRole" $keys.vault.role -}}
{{- $_ := set $env "Operations__SecretChannel__VaultJwtFile" "/var/run/secrets/honua-vault/token" -}}
{{- end -}}
{{- end -}}
{{- toJson $env -}}
{{- end -}}

{{- define "honua.validateManagedKeyEnvName" -}}
{{- $name := lower (replace ":" "__" .) -}}
{{- if or (eq $name "security__connectionencryption__masterkey") (eq $name "honua_connection_encryption_master_key") (regexMatch "^operations__secretchannel__(keyringprovider|keyringcertificate.*|awskms.*|vault.*)$" $name) -}}
{{- fail (printf "Remove %s from environment overrides. Configure managed key custody through security.managedKeys." .) -}}
{{- end -}}
{{- end -}}

{{- define "honua.validateManagedKeys" -}}
{{- $provider := include "honua.managedKeysProvider" . -}}
{{- if and (not $provider) (ne (include "honua.isLocalEnvironment" .) "true") -}}
{{- fail "security.managedKeys.provider is required outside Development and Test. Set it to AwsKms or VaultTransit." -}}
{{- end -}}
{{- if $provider -}}
{{- if not (has $provider (list "AwsKms" "VaultTransit")) -}}
{{- fail "security.managedKeys.provider must be AwsKms or VaultTransit." -}}
{{- end -}}
{{- $keys := .Values.security.managedKeys -}}
{{- if or (not .Values.serviceAccount.name) (eq .Values.serviceAccount.name "default") -}}
{{- fail "security.managedKeys requires a named workload serviceAccount." -}}
{{- end -}}
{{- if and (eq (include "honua.migrationsJob.enabled" .) "true") (eq (include "honua.migrationsJob.serviceAccountName" .) "default") -}}
{{- fail "security.managedKeys requires a named workload service account for the migration hook. Pre-create it or set migrations.job.serviceAccountName to an existing account." -}}
{{- end -}}
{{- if eq $provider "AwsKms" -}}
{{- $arn := "^arn:aws[a-z-]*:kms:[a-z0-9-]+:[0-9]{12}:key/([0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}|mrk-[0-9a-fA-F]{32})$" -}}
{{- if or (not (regexMatch $arn $keys.aws.keyRingKeyArn)) (not (regexMatch $arn $keys.aws.connectionKeyArn)) (eq $keys.aws.keyRingKeyArn $keys.aws.connectionKeyArn) -}}
{{- fail "security.managedKeys.aws requires two distinct immutable KMS key ARNs." -}}
{{- end -}}
{{- if eq (include "honua.gpJobs.enabled" .) "true" -}}
{{- $gp := include "honua.gpJobs.values" . | fromJson -}}
{{- $worker := include "honua.gpJobs.serviceAccountName" . -}}
{{- $local := eq (include "honua.gpJobs.namespace" .) .Release.Namespace -}}
{{- $migration := and (eq (include "honua.migrationsJob.enabled" .) "true") (eq $worker (include "honua.migrationsJob.serviceAccountName" .)) -}}
{{- if or (not (dig "serviceAccount" "name" "" $gp)) (eq $worker "default") (and $local (or $migration (eq $worker (include "honua.serviceAccountName" .)))) -}}
{{- fail "security.managedKeys requires a dedicated worker service account for Kubernetes geoprocessing Jobs." -}}
{{- end -}}
{{- if and (eq (dig "workload" "runtimeProfile" "managed" $gp) "native") (ne (include "honua.gpJobs.scoped" .) "true") -}}
{{- fail "Native managed-key workers require environmentScope=worker." -}}
{{- end -}}
{{- end -}}
{{- else -}}
{{- if eq (include "honua.gpJobs.enabled" .) "true" -}}
{{- fail "VaultTransit requires a projected workload JWT. Kubernetes geoprocessing Job pods cannot mount it." -}}
{{- end -}}
{{- if not (regexMatch "^https://([A-Za-z0-9.-]+|\\[[0-9A-Fa-f:]+\\])(:[0-9]{1,5})?/?$" $keys.vault.address) -}}
{{- fail "security.managedKeys.vault.address must be an HTTPS origin." -}}
{{- end -}}
{{- range $value := list $keys.vault.keyRingKey $keys.vault.connectionKey $keys.vault.transitMount $keys.vault.authMount $keys.vault.role -}}
{{- if not (regexMatch "^[A-Za-z0-9_-][A-Za-z0-9_.-]*$" $value) -}}
{{- fail "security.managedKeys.vault requires valid key names, mounts, and a role." -}}
{{- end -}}
{{- end -}}
{{- if or (eq $keys.vault.keyRingKey $keys.vault.connectionKey) (not (trim $keys.vault.audience)) -}}
{{- fail "security.managedKeys.vault requires two distinct Transit keys and a JWT audience." -}}
{{- end -}}
{{- end -}}
{{- end -}}
{{- $gp := include "honua.gpJobs.values" . | fromJson -}}
{{- range $source := list .Values.config.env .Values.secret.env -}}
{{- range $name, $value := $source -}}
{{- if $value -}}{{- include "honua.validateManagedKeyEnvName" $name -}}{{- end -}}
{{- end -}}
{{- end -}}
{{- range $name, $_ := (get $gp "workerEnv" | default dict) -}}
{{- include "honua.validateManagedKeyEnvName" $name -}}
{{- end -}}
{{- range .Values.extraEnv -}}
{{- include "honua.validateManagedKeyEnvName" .name -}}
{{- end -}}
{{- range (include "honua.gpJobs.workerSecretKeys" . | fromJsonArray) -}}
{{- include "honua.validateManagedKeyEnvName" . -}}
{{- end -}}
{{- end -}}
