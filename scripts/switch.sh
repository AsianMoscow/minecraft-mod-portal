#!/usr/bin/env bash
# Run from the private release root. Both releases must already be staged.
set -euo pipefail
project=${1:?project}
target=${2:?target SHA}
previous=${3:?rollback SHA}
[[ $target != "$previous" ]]

dc() {
    MMP_IMAGE_TAG="git-$sha" docker compose --env-file "$sha/.env" \
        -p "$project" -f "$sha/compose.prod.yaml" "$@"
}

for sha in "$previous" "$target"; do
    [[ $sha =~ ^[0-9a-f]{40}$ ]]
    read -r checksum image < "$sha.manifest"
    [[ $checksum =~ ^[0-9a-f]{64}$ ]]
    printf '%s  %s\n' "$checksum" "$sha/compose.prod.yaml" | sha256sum -c -
    test -f "$sha/.env"
    tag="mmp-web:git-$sha"
    test "$(docker image inspect -f '{{.Id}} {{index .Config.Labels "org.opencontainers.image.revision"}}' "$tag")" = "$image $sha"
    dc config -q
    dc config --format json | python3 -c '
import json, sys
services = json.load(sys.stdin)["services"]
sys.exit(any(services[name]["image"] != sys.argv[1] for name in ("web", "worker", "beat")))
' "$tag"
done

dc up -d --no-deps --no-build --pull never --wait --wait-timeout 300 web worker beat
for service in web worker beat; do
    test "$(docker inspect -f '{{.Image}} {{.Config.Image}}' "$(dc ps -q "$service")")" = "$image $tag"
done
