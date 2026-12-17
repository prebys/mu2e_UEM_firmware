#!/usr/bin/env bash
set -euo pipefail

# Restore a trusted transfer archive over a fresh clone.
# The optional first argument is the tar path; the optional second is the
# destination path. By default it creates workspace/ in the current directory.
SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
ARCHIVE="${1:-${SCRIPT_DIR}/mu2e_UEM_firmware-local-files.tar}"
DESTINATION="${2:-${PWD}/workspace}"
REMOTE="git@github.com:prebys/mu2e_UEM_firmware.git"

if [[ ! -f "${ARCHIVE}" ]]; then
    echo "Error: transfer archive not found: ${ARCHIVE}" >&2
    exit 1
fi

if [[ -e "${DESTINATION}" || -L "${DESTINATION}" ]]; then
    echo "Error: destination already exists: ${DESTINATION}" >&2
    echo "Move it aside or pass a different destination as argument 2." >&2
    exit 1
fi

if [[ -f "${ARCHIVE}.sha256" ]]; then
    (cd -- "$(dirname -- "${ARCHIVE}")" && sha256sum --check -- "$(basename -- "${ARCHIVE}.sha256")")
else
    echo "Warning: no checksum file found; continuing without checksum verification." >&2
fi

PARENT="$(dirname -- "${DESTINATION}")"
mkdir -p -- "${PARENT}"
TEMP_DIR="$(mktemp -d -- "$(realpath -- "${PARENT}")/.restore.XXXXXXXX")"
trap 'rm -rf -- "${TEMP_DIR}"' EXIT
SNAPSHOT="${TEMP_DIR}/transfer/.snapshot"
tar --list --file="${ARCHIVE}" > "${TEMP_DIR}/members"
if grep -Fxq 'transfer/.snapshot/HEAD' "${TEMP_DIR}/members"; then
    tar --extract --file="${ARCHIVE}" --directory="${TEMP_DIR}" transfer/.snapshot
    HEAD_ID="$(cat "${SNAPSHOT}/HEAD")"
    BRANCH="$(cat "${SNAPSHOT}/branch")"
    git clone --no-checkout -- "${REMOTE}" "${DESTINATION}"
    if [[ -f "${SNAPSHOT}/local.bundle" ]]; then
        git -C "${DESTINATION}" fetch --no-tags "${SNAPSHOT}/local.bundle" HEAD
    fi
    if [[ -n "${BRANCH}" ]]; then
        git -C "${DESTINATION}" checkout -B "${BRANCH}" "${HEAD_ID}"
    else
        git -C "${DESTINATION}" checkout --detach "${HEAD_ID}"
    fi
    if [[ -s "${SNAPSHOT}/index.patch" ]]; then
        git -C "${DESTINATION}" apply --index "${SNAPSHOT}/index.patch"
    fi
    if [[ -s "${SNAPSHOT}/worktree.patch" ]]; then
        git -C "${DESTINATION}" apply "${SNAPSHOT}/worktree.patch"
    fi
    echo "Restored commit: $(git -C "${DESTINATION}" rev-parse HEAD)"
else
    echo "Warning: legacy archive has no commit history. Restoring over the current remote checkout." >&2
    git clone -- "${REMOTE}" "${DESTINATION}"
fi
tar --extract --file="${ARCHIVE}" --directory="${DESTINATION}" \
    --exclude='.git' --exclude='transfer/.snapshot'

echo "Project restored to: ${DESTINATION}"
echo "Local overlay status:"
git -C "${DESTINATION}" status --short --untracked-files=all
