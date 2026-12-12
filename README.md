# mlwr-pltfrm

The Helm chart at [`charts/karton-playground`](charts/karton-playground) deploys
[CERT Polska's Karton Playground](https://github.com/CERT-Polska/karton-playground)
on Kubernetes. It includes MWDB and its web UI, PostgreSQL, Redis, Silo object
storage, and the Karton router, garbage collector, classifier, archive extractor,
dashboard, YARA matcher, and MWDB reporter. The config extractor is deployed when
you supply Malduck modules.

## Install

Use Helm 3 with a Kubernetes cluster that can pull the upstream images and
provision `ReadWriteOnce` volumes. The chart uses the default StorageClass;
override `persistence.storageClass` if needed. For a disposable playground,
set `persistence.enabled=false` at install time.

```sh
helm upgrade --install playground ./charts/karton-playground \
  --namespace karton --create-namespace --wait --timeout 10m
```

In separate terminals, forward the interfaces you want to use:

```sh
kubectl -n karton port-forward svc/playground-mwdb-web 8080:80
kubectl -n karton port-forward deploy/playground-karton-dashboard 8030:5000
kubectl -n karton port-forward deploy/playground-silo 8070:8070 8090:9000
```

- **MWDB:** <http://127.0.0.1:8080>, username `admin`.
- **Karton dashboard:** <http://127.0.0.1:8030>.
- **Silo console:** <http://127.0.0.1:8070>, username `mwdb`. The S3 API is forwarded to port `8090`.

Read the generated login passwords:

```sh
kubectl -n karton get secret playground-credentials \
  -o jsonpath='{.data.mwdb-admin-password}' | base64 --decode; echo
kubectl -n karton get secret playground-credentials \
  -o jsonpath='{.data.silo-root-password}' | base64 --decode; echo
```

Helm reuses the generated Secret on upgrades that connect to the cluster. For
offline rendering or GitOps, set `existingSecret` to a Secret in the release
namespace containing `postgres-password`, `silo-root-password`,
`mwdb-admin-password`, and `mwdb-secret-key`. Set `mwdb-admin-password` to the
actual admin password if using an existing MWDB database, since the reporter
also uses it. Updating the Secret alone does not reset existing database or
MWDB account passwords.

This is a single-instance playground. Use a trusted cluster. PostgreSQL,
Redis, and Silo data survive Pod replacement with
persistence enabled. `helm uninstall` keeps the claims and generated credentials
for recovery. Reinstall with the same release name and namespace to reuse them.
For a full teardown, delete the retained claims and Secret explicitly; the
StorageClass reclaim policy controls deletion of the underlying volumes.

## Publish MWDB over HTTPS

Point your MWDB hostname at a public Ingress controller and provide a TLS
Secret for that hostname in the `karton` namespace. Save the settings below as
`ingress-values.yaml` and replace the example hostname, class, and Secret name.

```yaml
ingress:
  enabled: true
  className: your-public-ingress-class
  host: mwdb.example.com
  tlsSecretName: mwdb-tls
```

```sh
helm upgrade playground ./charts/karton-playground \
  --namespace karton --reuse-values -f ingress-values.yaml --wait --timeout 10m
```

Visit `https://mwdb.example.com` to reach the MWDB UI and its `/api/` endpoint.
MWDB uses that HTTPS hostname for generated links. Configure HTTP-to-HTTPS
redirection and the upload body size limit on your Ingress controller as
needed. Use `ingress.annotations` for controller-specific settings; set the
controller's upload limit at least as high as `mwdbWeb.maxUploadSize` (50M by
default).

The Karton dashboard and Silo console listen only on Pod loopback. Use the
deployment port-forwards above to access them. PostgreSQL, Redis, the Silo S3
API, and the MWDB backend retain cluster-internal Services for the workloads
that need them.

## Classification and MWDB reporting

The MWDB reporter uploads unrecognized files by default, including extracted
files the classifier cannot identify. Set `karton.reporter.reportUnrecognized=false`
to skip them.

The [Detect It Easy worker](https://github.com/ozeliurs/karton-die-classifier)
is enabled by default. It runs DiE 4.0.0 with Karton Core 5.9.1. The MWDB reporter
attaches detections to samples as `die:` tags for executable format,
architecture, compiler, packer, and protector when DiE identifies them.

The chart pins the [tested hardened build](https://github.com/ozeliurs/karton-die-classifier/actions/runs/49028059568)
by digest and schedules it on `linux/amd64` nodes. It runs as UID/GID `10001`
with no Linux capabilities, a read-only root filesystem, and writable `/tmp`.

| Helm value under `karton.dieClassifier` | Default | Purpose |
| --- | --- | --- |
| `scanTimeout` | `60` | Seconds per DiE subprocess (`KARTON_DIE_SCAN_TIMEOUT`) |
| `maxFileSizeMiB` | `50` | Skip samples larger than this size (`KARTON_DIE_MAX_FILE_SIZE_MIB`) |
| `resources.limits` | `1` CPU, `512Mi` memory | Per-container resource limits |

Set `karton.dieClassifier.enabled=false` to disable the worker.

## YARA scanning with YARA Forge

The Karton YARA matcher uses the [YARA Forge Extended bundle](https://github.com/YARAHQ/yara-forge),
which includes Malpedia rules. The matcher scans supported Karton samples
locally, and the MWDB reporter writes hits as `yara:` tags.

The matcher downloads the bundle on first startup. Every Monday at 06:00 UTC,
the `playground-yara-refresh` CronJob downloads the latest bundle, compiles it
with the matcher's YARA engine, and caches validated rules in Silo. It rolls out
only the matcher when the cached bundle differs from its last applied update.
Failed downloads or invalid rule bundles leave the running matcher in place.

The matcher init container and updater need outbound HTTPS access to the
release archive. The default updater requires Kubernetes 1.27 or newer for UTC
scheduling. Configure `karton.yaramatcher.updates.schedule` to change the
schedule, `karton.yaramatcher.updates.enabled=false` to disable weekly updates,
or `karton.yaramatcher.archiveUrl` to use another YARA Forge bundle or ZIP
mirror. Set `karton.yaramatcher.enabled=false` to disable both the worker and
its updater. The upstream matcher image is published for `linux/amd64`.

To pick up the new chart defaults on an existing release while preserving overrides,
upgrade with Helm 3.14 or newer:

```sh
helm upgrade playground ./charts/karton-playground \
  --namespace karton --reset-then-reuse-values --wait --timeout 10m
```

To refresh immediately:

```sh
kubectl -n karton create job --from=cronjob/playground-yara-refresh \
  "playground-yara-refresh-$(date +%s)"
```

## Archive extraction

The archive extractor is enabled by default. It unpacks archives and email
attachments recognized by the classifier and sends extracted files back through
Karton for classification and analysis.

The upstream image is built for `linux/amd64`. Its ZipJail unpacker can require
`SYS_PTRACE`, which the chart grants only to the archive extractor container.
If your cluster policy disallows that capability, set
`karton.archiveExtractor.enabled=false`. If your runtime supports ZipJail
without it, remove the capability with
`--set-json 'karton.archiveExtractor.securityContext.capabilities.add=[]'`.

## Enable config extraction

Malduck needs a module and YARA rules to start the extractor. To use the sample
NjRAT module from the upstream playground, create a ConfigMap:

```sh
git clone https://github.com/CERT-Polska/karton-playground.git
kubectl -n karton create configmap playground-malduck \
  --from-file=./karton-playground/malduck-modules/njrat/
```

Save these overrides as `extractor-values.yaml`; `items` reconstructs the
Python package directory inside the container.

```yaml
karton:
  extractor:
    modulesConfigMap: playground-malduck
    items:
      - key: __init__.py
        path: njrat/__init__.py
      - key: njrat.py
        path: njrat/njrat.py
      - key: njrat.yar
        path: njrat/njrat.yar
```

```sh
helm upgrade playground ./charts/karton-playground \
  --namespace karton --reuse-values -f extractor-values.yaml --wait --timeout 10m
```

Restart `deployment/playground-karton-config-extractor` after changing the
ConfigMap so the extractor reloads the modules.
