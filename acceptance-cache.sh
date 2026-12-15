# Sourced by both acceptance entry points; validate before creating any cache paths.
cache_outside_git() {
  # Ignore inherited Git settings and detect other users' worktrees as well.
  if env -i PATH="$PATH" GIT_CONFIG_GLOBAL=/dev/null GIT_CONFIG_NOSYSTEM=1 GIT_DISCOVERY_ACROSS_FILESYSTEM=1 \
    git -c 'safe.directory=*' -C "$1" rev-parse --absolute-git-dir >/dev/null 2>&1; then
    echo "Cache must be outside Git worktrees and repositories: $1" >&2
    return 1
  fi
}

resolve_cache_root() (
  option=$1 path=$2 real_home=$3
  shift 3
  case "$path" in
    /*) ;;
    *) echo "$option must be an absolute path" >&2; exit 1 ;;
  esac
  suffix=
  while [ ! -d "$path" ]; do
    component=$(basename "$path")
    case "$component" in
      .|..) echo "Cannot resolve $option: $path" >&2; exit 1 ;;
    esac
    if [ -e "$path" ] || [ -L "$path" ]; then
      echo "Cache path is not a directory: $path" >&2
      exit 1
    fi
    suffix="/$component$suffix"
    path=$(dirname "$path")
  done
  path=$(CDPATH= cd "$path" && pwd -P) || exit 1
  root=${path%/}$suffix
  root=${root:-/}
  case "$root/" in
    //|"$real_home/"|*/agentic-env-local-ci.*/*|*/agentic-env-smoke.*/*|*/agentic-env-acceptance.*/*)
      echo "$option must be outside disposable HOME/work directories, not HOME or /: $root" >&2
      exit 1 ;;
  esac
  case "$real_home/" in
    "$root/"*) echo "$option must not contain HOME: $root" >&2; exit 1 ;;
  esac
  for forbidden do
    case "$root/" in
      "$forbidden/"*) echo "$option must be outside $forbidden: $root" >&2; exit 1 ;;
    esac
    case "$forbidden/" in
      "$root/"*) echo "$option must not contain $forbidden: $root" >&2; exit 1 ;;
    esac
  done
  cache_outside_git "$path" || exit 1
  printf '%s\n' "$root"
)

validate_cache_types() (
  # Paths inside the disposable acceptance HOME: only their types matter.
  for directory do
    if [ -L "$directory" ]; then
      echo "Cache directory must not be a symlink: $directory" >&2
      exit 1
    elif [ -e "$directory" ] && [ ! -d "$directory" ]; then
      echo "Cache path is not a directory: $directory" >&2
      exit 1
    fi
  done
)

validate_cache_dirs() (
  # Callers list parents before leaves so no derived symlink is traversed.
  for directory do
    validate_cache_types "$directory" || exit 1
    if [ -d "$directory" ]; then
      cache_outside_git "$directory" || exit 1
    fi
  done
)

validate_acceptance_cache() {
  validate_cache_dirs "$1" "$1/npm" "$1/npm/_cacache" "$1/artifacts" "$1/uv" "$1/python-downloads"
}
