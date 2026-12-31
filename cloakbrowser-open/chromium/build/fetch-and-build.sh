#!/usr/bin/env bash
# Reproducible clean-room source-build pipeline for ungoogled-chromium 159 +
# cloakbrowser-open C++17 component and patch series.
#
# Usage:
#   ./fetch-and-build.sh --check-only
#   ./fetch-and-build.sh [--work-dir DIR] [--jobs N] [--skip-tests]
set -euo pipefail

CHROMIUM_VERSION="${CHROMIUM_VERSION:-159.0.8154.58}"
UNGOOGLED_REPO="${UNGOOGLED_REPO:-https://github.com/ungoogled-software/ungoogled-chromium.git}"
UNGOOGLED_REF="${UNGOOGLED_REF:-159.0.8154.58-1}"
DEPOT_TOOLS_REPO="${DEPOT_TOOLS_REPO:-https://chromium.googlesource.com/chromium/tools/depot_tools.git}"

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
CHROMIUM_DIR="$(cd "${SCRIPT_DIR}/.." && pwd)"
OPEN_ROOT="$(cd "${CHROMIUM_DIR}/.." && pwd)"
PATCHES_DIR="${CHROMIUM_DIR}/patches"
CORE_SRC_DIR="${CHROMIUM_DIR}/src/components/cloakbrowser"
ARGS_GN="${SCRIPT_DIR}/args.gn"
PERSONA_JSON="${OPEN_ROOT}/cloakbrowser_open/data/open-personas.json"

CHECK_ONLY=0
SKIP_TESTS=0
WORK_DIR="${WORK_DIR:-${PWD}/chromium-build-work}"
JOBS="${JOBS:-$(nproc 2>/dev/null || echo 4)}"

usage() {
  cat <<EOF
Usage: $(basename "$0") [OPTIONS]

Options:
  --check-only     Validate host resources, tools, GN args, C++ core files, and
                   patch series without fetching Chromium source.
  --work-dir DIR   Working directory for depot_tools and Chromium checkout
                   (default: ./chromium-build-work).
  --jobs N         Parallel ninja jobs (default: nproc=${JOBS}).
  --skip-tests     Skip post-build probe/throttle verification.
  -h, --help       Show this help message.

Environment overrides:
  CHROMIUM_VERSION  Pinned Chromium tag (default: ${CHROMIUM_VERSION})
  UNGOOGLED_REF     ungoogled-chromium git ref (default: ${UNGOOGLED_REF})
EOF
}

while [[ $# -gt 0 ]]; do
  case "$1" in
    --check-only)
      CHECK_ONLY=1
      shift
      ;;
    --work-dir)
      WORK_DIR="$2"
      shift 2
      ;;
    --jobs)
      JOBS="$2"
      shift 2
      ;;
    --skip-tests)
      SKIP_TESTS=1
      shift
      ;;
    -h|--help)
      usage
      exit 0
      ;;
    *)
      echo "[ERROR] Unknown argument: $1" >&2
      usage >&2
      exit 2
      ;;
  esac
done

log() {
  printf '[cloakbrowser-build] %s\n' "$*"
}

warn() {
  printf '[cloakbrowser-build][WARN] %s\n' "$*" >&2
}

fail() {
  printf '[cloakbrowser-build][FAIL] %s\n' "$*" >&2
  exit 1
}

check_host_resources() {
  local cpus ram_kb ram_gib disk_kb disk_gib
  cpus="$(nproc 2>/dev/null || echo 1)"
  ram_kb="$(awk '/MemTotal:/ {print $2}' /proc/meminfo 2>/dev/null || echo 0)"
  ram_gib=$(( ram_kb / 1024 / 1024 ))
  local check_path="${WORK_DIR}"
  [[ -d "${check_path}" ]] || check_path="${PWD}"
  disk_kb="$(df -Pk "${check_path}" 2>/dev/null | awk 'NR==2 {print $4}' || echo 0)"
  disk_gib=$(( disk_kb / 1024 / 1024 ))

  log "Host resources: ${cpus} CPU cores, ~${ram_gib} GiB RAM, ~${disk_gib} GiB free disk at ${check_path}"
  if (( ram_gib < 32 )); then
    warn "Recommended RAM for full Chromium linking is >= 32 GiB (detected ~${ram_gib} GiB)."
  fi
  if (( disk_gib < 120 )); then
    warn "Recommended free disk space for Chromium checkout + build is >= 120 GiB (detected ~${disk_gib} GiB)."
  fi
}

check_required_tools() {
  local missing=()
  for tool in git python3 patch; do
    if ! command -v "${tool}" >/dev/null 2>&1; then
      missing+=("${tool}")
    fi
  done
  if ! command -v curl >/dev/null 2>&1 && ! command -v wget >/dev/null 2>&1; then
    missing+=("curl-or-wget")
  fi
  if (( ${#missing[@]} > 0 )); then
    fail "Missing required host tool(s): ${missing[*]}"
  fi
  log "Core host tools present: git, python3, patch, curl/wget (gn/autoninja provided via depot_tools)."
}

check_repo_assets() {
  [[ -s "${ARGS_GN}" ]] || fail "Missing or empty GN args file: ${ARGS_GN}"
  [[ -s "${PERSONA_JSON}" ]] || fail "Missing open persona dataset: ${PERSONA_JSON}"
  [[ -d "${CORE_SRC_DIR}" ]] || fail "Missing C++ core component dir: ${CORE_SRC_DIR}"

  local required_core=(
    "BUILD.gn"
    "switches.h"
    "switches.cc"
    "prng.h"
    "prng.cc"
    "persona_tables.h"
    "persona_tables.cc"
    "fingerprint_config.h"
    "fingerprint_config.cc"
    "tests/cloakbrowser_core_test.cc"
    "tests/Makefile"
  )
  for rel in "${required_core[@]}"; do
    [[ -f "${CORE_SRC_DIR}/${rel}" ]] || fail "Missing required core file: ${CORE_SRC_DIR}/${rel}"
  done
  log "Verified all ${#required_core[@]} C++17 core component files and open-personas.json."

  python3 "${PATCHES_DIR}/validate_patches.py"
}

log "Target revision: ungoogled-chromium ${CHROMIUM_VERSION}"
check_host_resources
check_required_tools
check_repo_assets

if (( CHECK_ONLY == 1 )); then
  log "Pre-flight --check-only completed successfully."
  exit 0
fi

# ---------------------------------------------------------------------------
# Full reproducible source build
# ---------------------------------------------------------------------------
mkdir -p "${WORK_DIR}"
WORK_DIR="$(cd "${WORK_DIR}" && pwd)"
DEPOT_TOOLS_DIR="${WORK_DIR}/depot_tools"
CHROMIUM_ROOT="${WORK_DIR}/chromium"
SRC_DIR="${CHROMIUM_ROOT}/src"
UNGOOGLED_DIR="${WORK_DIR}/ungoogled-chromium"
OUT_DIR="${SRC_DIR}/out/Release"

if [[ ! -d "${DEPOT_TOOLS_DIR}" ]]; then
  log "Cloning depot_tools..."
  git clone --depth=1 "${DEPOT_TOOLS_REPO}" "${DEPOT_TOOLS_DIR}"
fi
export PATH="${DEPOT_TOOLS_DIR}:${PATH}"
export DEPOT_TOOLS_UPDATE=0

if [[ ! -d "${SRC_DIR}" ]]; then
  mkdir -p "${CHROMIUM_ROOT}"
  log "Fetching Chromium source tree (no hooks yet)..."
  (cd "${CHROMIUM_ROOT}" && fetch --nohooks chromium)
fi

log "Checking out pinned Chromium tag ${CHROMIUM_VERSION}..."
(
  cd "${SRC_DIR}"
  git fetch --tags origin "refs/tags/${CHROMIUM_VERSION}:refs/tags/${CHROMIUM_VERSION}"
  git checkout -f "refs/tags/${CHROMIUM_VERSION}"
  gclient sync --with_branch_heads --with_tags --no-history --reset --force
)

if [[ ! -d "${UNGOOGLED_DIR}" ]]; then
  log "Cloning ungoogled-chromium (${UNGOOGLED_REF})..."
  git clone "${UNGOOGLED_REPO}" "${UNGOOGLED_DIR}"
fi
(
  cd "${UNGOOGLED_DIR}"
  git fetch --all --tags
  git checkout -f "${UNGOOGLED_REF}"
)

log "Applying ungoogled-chromium pruning, patches, and domain substitution..."
python3 "${UNGOOGLED_DIR}/utils/prune_binaries.py" "${SRC_DIR}" "${UNGOOGLED_DIR}/pruning.list"
python3 "${UNGOOGLED_DIR}/utils/patches.py" apply "${SRC_DIR}" "${UNGOOGLED_DIR}/patches"
python3 "${UNGOOGLED_DIR}/utils/domain_substitution.py" apply -r "${UNGOOGLED_DIR}/domain_regex.list" -f "${UNGOOGLED_DIR}/domain_substitution.list" -c "${WORK_DIR}/domsubcache.tar.gz" "${SRC_DIR}"

log "Installing clean-room //components/cloakbrowser C++17 component..."
rm -rf "${SRC_DIR}/components/cloakbrowser"
cp -a "${CORE_SRC_DIR}" "${SRC_DIR}/components/cloakbrowser"

log "Applying cloakbrowser-open patch series (${PATCHES_DIR}/series)..."
while IFS= read -r patch_name || [[ -n "${patch_name}" ]]; do
  patch_name="${patch_name%%#*}"
  patch_name="$(echo "${patch_name}" | xargs)"
  [[ -z "${patch_name}" ]] && continue
  log "  applying ${patch_name}"
  patch -d "${SRC_DIR}" -p1 --batch --forward < "${PATCHES_DIR}/${patch_name}"
done < "${PATCHES_DIR}/series"

mkdir -p "${OUT_DIR}"
cp "${ARGS_GN}" "${OUT_DIR}/args.gn"
cp "${PERSONA_JSON}" "${OUT_DIR}/open-personas.json"

log "Running gn gen out/Release..."
(cd "${SRC_DIR}" && gn gen out/Release)

log "Compiling chrome and chromedriver with autoninja (-j ${JOBS})..."
(cd "${SRC_DIR}" && autoninja -C out/Release -j "${JOBS}" chrome chromedriver)

CHROME_BIN="${OUT_DIR}/chrome"
[[ -x "${CHROME_BIN}" ]] || fail "Expected built binary missing: ${CHROME_BIN}"

log "Verifying zero vendor endpoint strings in compiled chrome binary..."
if strings "${CHROME_BIN}" | grep -qi "cloakbrowser\.dev"; then
  fail "Unexpected vendor domain string found in compiled binary!"
fi
log "Verified zero vendor domain references in ${CHROME_BIN}."

if (( SKIP_TESTS == 0 )); then
  log "Running cloakbrowser_open probe and check-throttle against built binary..."
  PYTHONPATH="${OPEN_ROOT}" python3 -m cloakbrowser_open probe "${CHROME_BIN}"
  PYTHONPATH="${OPEN_ROOT}" python3 -m cloakbrowser_open check-throttle "${CHROME_BIN}"
fi

log "Build complete: ${CHROME_BIN} (open persona tables: ${OUT_DIR}/open-personas.json)"
