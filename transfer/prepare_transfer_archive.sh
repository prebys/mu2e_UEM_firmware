#!/usr/bin/env bash
set -euo pipefail
umask 077

# Save the checked-out revision and the local files a normal clone omits.
SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
REPO_DIR="$(cd -- "${SCRIPT_DIR}/.." && pwd)"
ARCHIVE="${1:-${SCRIPT_DIR}/mu2e_UEM_firmware-local-files.tar}"
[[ "${ARCHIVE}" == /* ]] || ARCHIVE="${PWD}/${ARCHIVE}"
MAIN_DATA="socketudp/data/data_20260303_134443_2026.03.04_18.40.55.dat"

cd -- "${REPO_DIR}"

if [[ ! -e .git ]]; then
    echo "Error: ${REPO_DIR} is not a Git checkout." >&2
    exit 1
fi

if [[ ! -f "${MAIN_DATA}" ]]; then
    echo "Error: main data file is missing: ${MAIN_DATA}" >&2
    exit 1
fi

if [[ -e "${ARCHIVE}" || -L "${ARCHIVE}" || -e "${ARCHIVE}.sha256" || -L "${ARCHIVE}.sha256" ]]; then
    echo "Error: archive or checksum already exists. Pass a new archive path as argument 1." >&2
    exit 1
fi

TEMP_DIR="$(mktemp -d -- "${SCRIPT_DIR}/.prepare.XXXXXXXX")"
trap 'rm -rf -- "${TEMP_DIR}"' EXIT
SNAPSHOT="${TEMP_DIR}/transfer/.snapshot"
mkdir -p -- "${SNAPSHOT}"

# The remote can be ahead, behind or on a divergent history. Save the
# precise checkout and bundle only commits a clone cannot supply.
HEAD_ID="$(git rev-parse HEAD)"
printf '%s\n' "${HEAD_ID}" > "${SNAPSHOT}/HEAD"
git branch --show-current > "${SNAPSHOT}/branch"
BASE="$(git rev-parse --verify -q refs/remotes/origin/main || true)"
if [[ -z "${BASE}" ]]; then
    git bundle create "${SNAPSHOT}/local.bundle" HEAD
elif ! git merge-base --is-ancestor "${HEAD_ID}" "${BASE}"; then
    git bundle create "${SNAPSHOT}/local.bundle" HEAD "^${BASE}"
fi

# Preserve staging, deletions and binary edits separately from untracked files.
git diff --cached --binary --no-ext-diff --no-textconv "${HEAD_ID}" -- > "${SNAPSHOT}/index.patch"
git diff --binary --no-ext-diff --no-textconv -- > "${SNAPSHOT}/worktree.patch"
FILE_LIST="${TEMP_DIR}/files"
SORTED_LIST="${TEMP_DIR}/sorted"
git ls-files --others --exclude-standard -z -- . ':(exclude)transfer/' > "${FILE_LIST}"

# Include the data and analysis outputs even when this checkout has local
# Git exclusions for those directories. Honor the repository's .gitignore
# rules (for example, other raw runs), then add the selected raw run.
git ls-files --others --exclude-per-directory=.gitignore -z -- socketudp/data python_analysis/exports >> "${FILE_LIST}"
printf '%s\0' "${MAIN_DATA}" >> "${FILE_LIST}"

sort -zu "${FILE_LIST}" > "${SORTED_LIST}"

mkdir -p -- "$(dirname -- "${ARCHIVE}")"
set -o noclobber
tar --create --file=- --directory="${TEMP_DIR}" transfer/.snapshot \
    --directory="${REPO_DIR}" --null --files-from="${SORTED_LIST}" > "${ARCHIVE}"
(
    cd -- "$(dirname -- "${ARCHIVE}")"
    sha256sum -- "$(basename -- "${ARCHIVE}")" > "$(basename -- "${ARCHIVE}").sha256"
)

echo "Created: ${ARCHIVE}"
echo "Source commit: ${HEAD_ID}"
echo "Checksum: ${ARCHIVE}.sha256"
echo "Payload files: $(tr -cd '\0' < "${SORTED_LIST}" | wc -c)"
du -h -- "${ARCHIVE}" "${ARCHIVE}.sha256"
