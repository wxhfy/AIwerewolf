#!/bin/sh
# Scan the index, including partially staged files. Never print matching lines.
set -eu
export LC_ALL=C
pattern='ark-[[:xdigit:]]{8}(-[[:xdigit:]]{4}){3}-[[:xdigit:]]{12}'
if git grep --cached --no-textconv -ailE -e "$pattern" -- >/dev/null; then
    echo "VolcEngine Ark key detected in staged files. Remove it and use an environment variable." >&2
    exit 1
else
    status=$?
    # A Git failure must not be treated as an empty result.
    [ "$status" -eq 1 ] || exit "$status"
fi
