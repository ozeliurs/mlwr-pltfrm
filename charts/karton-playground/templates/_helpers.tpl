{{- define "karton-playground.name" -}}
{{- $release := .root.Release.Name -}}
{{- if or (gt (len $release) 39) (not (regexMatch "^[a-z][a-z0-9-]*$" $release)) -}}
{{- $prefix := replace "." "-" $release -}}
{{- if regexMatch "^[0-9]" $prefix -}}
{{- $prefix = printf "kp-%s" $prefix -}}
{{- end -}}
{{- $release = printf "%s-%s" (trunc 32 $prefix | trimSuffix "-") (sha256sum $release | trunc 6) -}}
{{- end -}}
{{- printf "%s-%s" $release .component -}}
{{- end -}}

{{- define "karton-playground.labels" -}}
app.kubernetes.io/name: karton-playground
app.kubernetes.io/instance: {{ .root.Release.Name | quote }}
app.kubernetes.io/component: {{ .component }}
{{- end -}}

{{- define "karton-playground.secretName" -}}
{{- .Values.existingSecret | default (include "karton-playground.name" (dict "root" . "component" "credentials")) -}}
{{- end -}}

{{- define "karton-playground.secretEnv" -}}
- name: {{ .name }}
  valueFrom:
    secretKeyRef:
      name: {{ include "karton-playground.secretName" .root | quote }}
      key: {{ .key }}
{{- end -}}

{{- define "karton-playground.kartonEnv" -}}
- name: KARTON_REDIS_HOST
  value: {{ include "karton-playground.name" (dict "root" . "component" "redis") | quote }}
- name: KARTON_S3_BUCKET
  value: karton
{{ include "karton-playground.s3Env" . }}
{{- end -}}

{{- define "karton-playground.s3Env" -}}
- name: KARTON_S3_ADDRESS
  value: {{ printf "http://%s:9000" (include "karton-playground.name" (dict "root" . "component" "silo")) | quote }}
- name: KARTON_S3_ACCESS_KEY
  value: mwdb
{{ include "karton-playground.secretEnv" (dict "root" . "name" "KARTON_S3_SECRET_KEY" "key" "silo-root-password") }}
{{- end -}}

{{- define "karton-playground.yaraRulesEnv" -}}
- name: YARA_ARCHIVE_URL
  value: {{ required "karton.yaramatcher.archiveUrl is required when the YARA matcher is enabled" .Values.karton.yaramatcher.archiveUrl | quote }}
{{ include "karton-playground.s3Env" . }}
{{- end -}}

{{- define "karton-playground.workload" -}}
apiVersion: apps/v1
kind: Deployment
metadata:
  name: {{ include "karton-playground.name" . }}
  labels:
    {{- include "karton-playground.labels" . | nindent 4 }}
spec:
  strategy:
    type: Recreate
  selector:
    matchLabels:
      {{- include "karton-playground.labels" . | nindent 6 }}
  template:
    metadata:
      labels:
        {{- include "karton-playground.labels" . | nindent 8 }}
    spec:
      automountServiceAccountToken: false
      enableServiceLinks: false
      containers:
        - name: {{ .component }}
          image: {{ (index .root.Values .component).image | quote }}
          {{- with .command }}
          command: {{ toJson . }}
          {{- end }}
          {{- with .args }}
          args: {{ toJson . }}
          {{- end }}
          ports:
            {{- range $name, $port := .ports }}
            - name: {{ $name }}
              containerPort: {{ $port }}
            {{- end }}
          {{- with .env }}
          env:
            {{- . | nindent 12 }}
          {{- end }}
          readinessProbe:
            {{- toYaml .readiness | nindent 12 }}
            timeoutSeconds: 3
          resources:
            {{- toYaml (index .root.Values .component).resources | nindent 12 }}
          volumeMounts:
            {{- toYaml .mounts | nindent 12 }}
      volumes:
        {{- include "karton-playground.dataVolume" . | nindent 8 }}
{{- end -}}

{{- define "karton-playground.dataVolume" -}}
- name: data
  {{- if .root.Values.persistence.enabled }}
  persistentVolumeClaim:
    claimName: {{ include "karton-playground.name" . }}
  {{- else }}
  emptyDir: {}
  {{- end }}
{{- end -}}

{{- define "karton-playground.waitFor" -}}
- name: wait-for-services
  image: {{ .root.Values.waitImage | quote }}
  {{- with .securityContext }}
  securityContext:
    {{- toYaml . | nindent 4 }}
  {{- end }}
  command: [sh, "-ec"]
  args:
    - |
      {{- range $component, $port := .services }}
      until nc -z -w 2 {{ include "karton-playground.name" (dict "root" $.root "component" $component) }} {{ $port }}; do
        sleep 2
      done
      {{- end }}
{{- end -}}
