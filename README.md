# mlwr-pltfrm

The Helm chart at [`charts/karton-playground`](charts/karton-playground) deploys
[CERT Polska's Karton Playground](https://github.com/CERT-Polska/karton-playground)
on Kubernetes. It includes MWDB and its web UI, PostgreSQL, Redis, Silo object
storage, and the Karton router, garbage collector, classifier, dashboard, and
MWDB reporter. The config extractor is deployed when you supply Malduck modules.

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
kubectl -n karton port-forward svc/playground-karton-dashboard 8030:5000
kubectl -n karton port-forward svc/playground-silo 8070:8070 8090:9000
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

This is a single-instance playground. Services are cluster-internal; use a
trusted cluster. PostgreSQL, Redis, and Silo data survive Pod replacement with
persistence enabled. `helm uninstall` keeps the claims and generated credentials
for recovery. Reinstall with the same release name and namespace to reuse them.
For a full teardown, delete the retained claims and Secret explicitly; the
StorageClass reclaim policy controls deletion of the underlying volumes.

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
